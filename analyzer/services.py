import time
import datetime
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed  # outer pool only
from django.conf import settings
from .models import WalletRecord

BASE_URL = settings.ETHERSCAN_BASE_URL
API_KEY = settings.ETHERSCAN_API_KEY
CHAIN_ID = settings.ETHERSCAN_CHAIN_ID

# Shared progress tracker — updated during fetch_and_store_wallets
_fetch_progress = {'current': 0, 'total': 0, 'running': False, 'added': 0, 'updated': 0, 'log': []}

# Shared progress tracker — updated during refresh_all_token_counts
_token_progress = {'current': 0, 'total': 0, 'running': False, 'updated': 0}


def _call(params, retries=5):
    """Make a single Etherscan API call with retry logic and rate-limit backoff."""
    params = dict(params)  # don't mutate caller's dict
    params['apikey'] = API_KEY
    params['chainid'] = CHAIN_ID
    for _ in range(retries):
        try:
            resp = requests.get(BASE_URL, params=params, timeout=30)
            data = resp.json()
            # status=='1' means success; some endpoints return result directly
            if data.get('status') == '1':
                return data.get('result')
            # proxy endpoints don't use status field
            if 'result' in data and data.get('jsonrpc'):
                return data['result']
            # status=='0': empty result list (no txs) → return immediately, no retry
            if data.get('status') == '0':
                result = data.get('result')
                if isinstance(result, list):
                    return result
                # string result = API error message (invalid key, rate limit, etc.)
                result_str = str(result or '')
                if 'rate limit' in result_str.lower():
                    time.sleep(1)
                    continue
                return None
        except Exception:
            pass
        time.sleep(0.3)
    return None


# ---------------------------------------------------------------------------
# Etherscan data fetchers
# ---------------------------------------------------------------------------

def get_eth_price():
    result = _call({'module': 'stats', 'action': 'ethprice'})
    if result and isinstance(result, dict):
        return float(result.get('ethusd', 0))
    return 0


def get_balances_batch(addresses):
    """Fetch ETH balances for any number of addresses, batching 20 per API call."""
    balances = {}
    for i in range(0, len(addresses), 20):
        chunk = addresses[i:i + 20]
        result = _call({
            'module': 'account',
            'action': 'balancemulti',
            'address': ','.join(chunk),
            'tag': 'latest',
        })
        if result and isinstance(result, list):
            for item in result:
                balances[item['account'].lower()] = int(item['balance']) / 1e18
    return balances



def get_transactions(address):
    """
    Get the true total outgoing transaction count and recent txs for an address.

    Uses eth_getTransactionCount (wallet nonce) for the total count — this is
    one fast API call that returns the EXACT number of transactions ever sent
    FROM the address with NO 10,000-row cap (unlike txlist which silently
    truncates at 10,000 regardless of pagination).

    Fetches only the 100 most-recent txs via txlist for classification
    (type, freq cycle, purity analysis).

    Returns: (recent_100_txs, total_tx_count)
    """
    # True total count: nonce = number of txs ever sent from this address
    nonce_hex = _call({
        'module': 'proxy',
        'action': 'eth_getTransactionCount',
        'address': address,
        'tag': 'latest',
    })
    total = int(nonce_hex, 16) if nonce_hex else 0

    # Fetch recent 100 txs for classification (single page, no full scan needed)
    recent = []
    chunk = _call({
        'module': 'account',
        'action': 'txlist',
        'address': address,
        'startblock': 0,
        'endblock': 99999999,
        'page': 1,
        'offset': 100,
        'sort': 'desc',
    })
    if isinstance(chunk, list):
        recent = chunk

    return recent, total


def get_latest_block_addresses(limit=10):
    """
    Return up to `limit` unique EOA sender addresses from recent blocks.
    Returns list of (address, block_number) tuples.

    Fixes over old version:
    - Walks back up to 20 blocks (not 5) to handle sparse/empty blocks
    - Skips contract-created txs (no 'from')
    - Collects addresses spread across multiple blocks for diversity
    - Returns block_number alongside each address
    """
    block_hex = _call({'module': 'proxy', 'action': 'eth_blockNumber'})
    if not block_hex:
        return []

    latest = int(block_hex, 16)
    results = []   # list of (address, block_number)
    seen = set()

    for offset in range(300):
        blk_num = latest - offset
        block_result = _call({
            'module': 'proxy',
            'action': 'eth_getBlockByNumber',
            'tag': hex(blk_num),
            'boolean': 'true',
        })
        if not block_result or not isinstance(block_result, dict):
            continue

        txs = block_result.get('transactions', [])
        if not txs:
            continue  # empty block — skip silently

        for tx in txs:
            sender = tx.get('from', '').lower()
            if sender and sender not in seen:
                seen.add(sender)
                results.append((sender, blk_num))
            if len(results) >= limit:
                break

        if len(results) >= limit:
            break

    return results[:limit]


# ---------------------------------------------------------------------------
# AI-style heuristic classifiers
# ---------------------------------------------------------------------------

def _classify_type(address, transactions):
    """Classify wallet type using rule-based heuristics."""
    if not transactions:
        return 'U'

    address_lower = address.lower()
    outbound = [tx for tx in transactions if tx.get('from', '').lower() == address_lower]

    # Address Poisoning: overwhelmingly tiny outbound transfers (< 1000 wei)
    if outbound:
        tiny = [tx for tx in outbound if int(tx.get('value', 0)) < 1000]
        if len(tiny) > max(5, len(outbound) * 0.8):
            return 'AP'

    # Script / Auto: analyse inter-transaction intervals
    timestamps = sorted(int(tx.get('timeStamp', 0)) for tx in transactions if tx.get('timeStamp'))
    if len(timestamps) >= 5:
        intervals = [timestamps[i + 1] - timestamps[i] for i in range(len(timestamps) - 1)]
        avg = sum(intervals) / len(intervals)
        if avg > 0:
            variance = sum((x - avg) ** 2 for x in intervals) / len(intervals)
            std = variance ** 0.5
            cv = std / avg  # coefficient of variation
            if cv < 0.05:
                return 'S'   # Script: highly regular
            if cv < 0.20:
                return 'A'   # Auto: somewhat regular

    # Exchange: very high unique counterparty count
    counterparties = set()
    for tx in transactions:
        if tx.get('to'):
            counterparties.add(tx['to'].lower())
        if tx.get('from'):
            counterparties.add(tx['from'].lower())
    counterparties.discard(address_lower)
    if len(counterparties) > 50 and len(transactions) > 100:
        return 'E'

    return 'U'


def _classify_freq(transactions):
    """
    Determine Freq Cycle (D/W/M/Y) and Freq Tier (F1-F5) from timestamps.
    Picks the cycle where the per-period count lands in F3 or F4 first;
    falls back to the cycle with the highest non-F1 tier.
    """
    def tier_for(count):
        if count == 0:
            return 'F1'
        elif count <= 3:
            return 'F2'
        elif count <= 10:
            return 'F3'
        elif count <= 19:
            return 'F4'
        return 'F5'

    if not transactions:
        return 'M', 'F1'

    timestamps = [int(tx.get('timeStamp', 0)) for tx in transactions if tx.get('timeStamp')]
    if not timestamps:
        return 'M', 'F1'

    n = len(transactions)
    period_days = max(1, (max(timestamps) - min(timestamps)) / 86400)

    candidates = [
        ('D', tier_for(round(n / period_days))),
        ('W', tier_for(round(n / (period_days / 7)))),
        ('M', tier_for(round(n / (period_days / 30)))),
        ('Y', tier_for(round(n / (period_days / 365)))),
    ]

    for cycle, tier in candidates:
        if tier in ('F3', 'F4'):
            return cycle, tier

    # Fall back: pick the cycle with the best (highest) tier
    best = max(candidates, key=lambda x: x[1])
    return best


def _classify_purity(address, transactions):
    """
    P (Pure): only simple ETH transfers, no failed txs.
    C (Clean): any contract interaction or failed transaction present.
    """
    for tx in transactions:
        if tx.get('isError') == '1':
            return 'C'
        if tx.get('input', '0x') not in ('0x', '0X', ''):
            return 'C'
    return 'P'


def _calculate_tier(balance_usd):
    if balance_usd < 10_000:
        return 'L1'
    elif balance_usd < 100_000:
        return 'L2'
    elif balance_usd < 1_000_000:
        return 'L3'
    elif balance_usd < 10_000_000:
        return 'L4'
    return 'L5'


# ---------------------------------------------------------------------------
# Token count helper
# ---------------------------------------------------------------------------

def get_token_count(address):
    """
    Count the number of distinct ERC-20 tokens ever involved in transactions
    for the given address, using the tokentx endpoint.
    Returns an integer >= 0.
    """
    params = {
        'module': 'account',
        'action': 'tokentx',
        'address': address,
        'page': 1,
        'offset': 100,
        'sort': 'desc',
        'apikey': API_KEY,
        'chainid': CHAIN_ID,
    }
    try:
        resp = requests.get(BASE_URL, params=params, timeout=30)
        data = resp.json()
    except Exception:
        return 0

    result = data.get('result')
    # status='1' means records found; status='0' with list result means empty
    if not isinstance(result, list):
        return 0
    contracts = {tx.get('contractAddress', '').lower() for tx in result if tx.get('contractAddress')}
    return len(contracts)


def refresh_all_token_counts():
    """
    Background job: update token_count for every WalletRecord.
    Processes all addresses sequentially with a 0.21s sleep so we stay
    within Etherscan's free-tier rate limit (~5 req/s).
    Progress is tracked in _token_progress.
    """
    records = list(WalletRecord.objects.all().values_list('id', 'address'))
    total = len(records)

    _token_progress['total']   = total
    _token_progress['current'] = 0
    _token_progress['updated'] = 0
    _token_progress['running'] = True

    for pk, address in records:
        try:
            count = get_token_count(address)
            WalletRecord.objects.filter(pk=pk).update(token_count=count)
            _token_progress['updated'] += 1
        except Exception:
            pass
        _token_progress['current'] += 1
        time.sleep(0.21)

    _token_progress['running'] = False
    return _token_progress['updated']


def get_wallet_origin(address):
    """
    Fetch the very first transaction ever made BY or TO the address.
    Uses sort='asc', offset=1 so we get exactly the oldest transaction
    regardless of how many the wallet has (no 100-tx cap issue).

    Returns (wallet_created_date, funded_by_address) — both may be None/''.
    """
    first_txs = _call({
        'module': 'account',
        'action': 'txlist',
        'address': address,
        'startblock': 0,
        'endblock': 99999999,
        'page': 1,
        'offset': 1,
        'sort': 'asc',
    })
    if not isinstance(first_txs, list) or not first_txs:
        return None, ''

    tx = first_txs[0]
    ts = int(tx.get('timeStamp', 0))
    wallet_created_date = datetime.date.fromtimestamp(ts) if ts > 0 else None

    # Funded by: the sender of the first incoming tx that sent ETH to this address
    address_lower = address.lower()
    if tx.get('to', '').lower() == address_lower and int(tx.get('value', 0)) > 0:
        funded_by_addr = tx.get('from', '')
    else:
        # First tx was outgoing — fetch first incoming tx separately
        incoming_txs = _call({
            'module': 'account',
            'action': 'txlist',
            'address': address,
            'startblock': 0,
            'endblock': 99999999,
            'page': 1,
            'offset': 10,
            'sort': 'asc',
        })
        funded_by_addr = ''
        if isinstance(incoming_txs, list):
            for t in incoming_txs:
                if t.get('to', '').lower() == address_lower and int(t.get('value', 0)) > 0:
                    funded_by_addr = t.get('from', '')
                    break

    return wallet_created_date, funded_by_addr


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------

def _analyse_single(address, eth_balance, eth_price, block_number=None):
    """Full analysis for one address. Called concurrently."""
    transactions, total_tx_count = get_transactions(address)
    balance_usd = eth_balance * eth_price

    wallet_type = _classify_type(address, transactions)
    freq_cycle, freq_tier = _classify_freq(transactions)
    purity = _classify_purity(address, transactions)
    tier = _calculate_tier(balance_usd)
    has_tc = any(tx.get('isError') == '0' for tx in transactions)

    # Accurate wallet origin: uses a dedicated asc-sorted API call to get the
    # true first-ever transaction (not just oldest among the 100 most recent).
    wallet_created_date, funded_by_addr = get_wallet_origin(address)

    return {
        'address': address,
        'source': 'R',
        'type': wallet_type,
        'tier': tier,
        'review': 'A',
        'freq_cycle': freq_cycle,
        'freq_tier': freq_tier,
        'has_tc': has_tc,
        'purity': purity,
        'tx_in_period': total_tx_count,
        'balance': round(balance_usd, 2),
        'block_number': block_number,
        'funded_by': funded_by_addr,
        'wallet_created': wallet_created_date,
        'collection_date': datetime.date.today(),
        'token_count': get_token_count(address),
        'reviewer': 'AR',
    }


def fetch_and_store_wallets():
    """
    1. Get ETH/USD price.
    2. Fetch up to 10 unique sender addresses from the latest blocks.
    3. Batch-fetch ETH balances.
    4. Analyse each address concurrently (transactions + classification).
    5. Upsert results into WalletRecord.
    Returns: (list of WalletRecord, added, updated, updated_ids, error)
    """
    eth_price = get_eth_price()
    if eth_price == 0:
        return [], 0, 0, [], 'Could not retrieve ETH price from Etherscan'

    addr_block_pairs = get_latest_block_addresses(1000)
    if not addr_block_pairs:
        return [], 0, 0, [], 'Could not retrieve addresses from Etherscan'

    # Build lookup: address → block_number
    block_map = {addr: blk for addr, blk in addr_block_pairs}
    addresses = [addr for addr, _ in addr_block_pairs]

    balances = get_balances_batch(addresses)

    saved = []
    added = 0
    updated = 0
    updated_ids = []

    _fetch_progress['log'] = []
    _fetch_progress['added'] = 0
    _fetch_progress['updated'] = 0
    _fetch_progress['current'] = 0
    _fetch_progress['total'] = len(addresses)
    _fetch_progress['running'] = True   # flip last — poll can now safely read

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {
            executor.submit(_analyse_single, addr, balances.get(addr.lower(), 0), eth_price, block_map.get(addr)): addr
            for addr in addresses
        }
        try:
            for future in as_completed(futures, timeout=600):
                try:
                    data = future.result()
                    record, created = WalletRecord.objects.update_or_create(
                        address=data['address'],
                        defaults={k: v for k, v in data.items() if k != 'address'},
                    )
                    saved.append(record)
                    if created:
                        added += 1
                        _fetch_progress['added'] += 1
                    else:
                        updated += 1
                        updated_ids.append(record.id)
                        _fetch_progress['updated'] += 1
                    _fetch_progress['log'].append({
                        'address': data['address'],
                        'status': 'added' if created else 'updated',
                        'tier': data.get('tier', ''),
                        'type': data.get('type', ''),
                        'balance': data.get('balance', 0),
                        'tx': data.get('tx_in_period', 0),
                    })
                except Exception:
                    pass
                finally:
                    _fetch_progress['current'] += 1
        except Exception:
            saved_addresses = {r.address for r in saved}
            for future in futures:
                if future.done() and not future.exception():
                    try:
                        data = future.result()
                        if data['address'] not in saved_addresses:
                            record, created = WalletRecord.objects.update_or_create(
                                address=data['address'],
                                defaults={k: v for k, v in data.items() if k != 'address'},
                            )
                            saved.append(record)
                            saved_addresses.add(data['address'])
                            if created:
                                added += 1
                                _fetch_progress['added'] += 1
                            else:
                                updated += 1
                                updated_ids.append(record.id)
                                _fetch_progress['updated'] += 1
                            _fetch_progress['log'].append({
                                'address': data['address'],
                                'status': 'added' if created else 'updated',
                                'tier': data.get('tier', ''),
                                'type': data.get('type', ''),
                                'balance': data.get('balance', 0),
                                'tx': data.get('tx_in_period', 0),
                            })
                            _fetch_progress['current'] += 1
                    except Exception:
                        pass

    _fetch_progress['running'] = False
    _fetch_progress['current'] = 0
    _fetch_progress['total'] = 0
    # keep added/updated/log intact so frontend can read final summary
    return saved, added, updated, updated_ids, None
