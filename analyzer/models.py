from django.db import models


class WalletRecord(models.Model):
    SOURCE_CHOICES = [
        ('R', 'Real Time'),
        ('H', 'Historical'),
    ]
    TYPE_CHOICES = [
        ('U', 'Real User'),
        ('E', 'Exchange'),
        ('S', 'Script'),
        ('AP', 'Malicious'),
        ('A', 'Bridge'),
    ]
    TIER_CHOICES = [
        ('L1', 'L1 - Below $10K'),
        ('L2', 'L2 - $10K to $99K'),
        ('L3', 'L3 - $100K to $999K'),
        ('L4', 'L4 - $1M to $9.9M'),
        ('L5', 'L5 - $10M and above'),
    ]
    REVIEW_CHOICES = [
        ('A', 'Auto'),
        ('M', 'Manual'),
    ]
    FREQ_CYCLE_CHOICES = [
        ('D', 'Day'),
        ('W', 'Week'),
        ('M', 'Month'),
        ('Y', 'Year'),
    ]
    FREQ_TIER_CHOICES = [
        ('F1', 'F1 - 0 TX'),
        ('F2', 'F2 - 1-3 TX'),
        ('F3', 'F3 - 4-10 TX'),
        ('F4', 'F4 - 11-19 TX'),
        ('F5', 'F5 - 20+ TX'),
    ]
    PURITY_CHOICES = [
        ('C', 'Clean'),
        ('P', 'Toxic'),
    ]
    REVIEWER_CHOICES = [
        ('MR', 'Manual Review'),
        ('AR', 'AI Review'),
    ]

    address = models.CharField(max_length=42, unique=True, db_index=True)
    source = models.CharField(max_length=1, choices=SOURCE_CHOICES, default='R')
    type = models.CharField(max_length=2, choices=TYPE_CHOICES, default='U')
    tier = models.CharField(max_length=2, choices=TIER_CHOICES, default='L1')
    review = models.CharField(max_length=1, choices=REVIEW_CHOICES, default='A')
    freq_cycle = models.CharField(max_length=1, choices=FREQ_CYCLE_CHOICES, default='M')
    freq_tier = models.CharField(max_length=2, choices=FREQ_TIER_CHOICES, default='F1')
    has_tc = models.BooleanField(default=False)
    purity = models.CharField(max_length=1, choices=PURITY_CHOICES, default='C')
    tx_in_period = models.IntegerField(default=0)
    balance = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    block_number = models.BigIntegerField(null=True, blank=True)
    funded_by = models.CharField(max_length=255, blank=True, default='')
    wallet_created = models.DateField(null=True, blank=True)
    collection_date = models.DateField(null=True, blank=True)
    token_count = models.IntegerField(default=0)
    reviewer = models.CharField(max_length=2, choices=REVIEWER_CHOICES, default='MR')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'wallet_records'
        ordering = ['-updated_at']

    def __str__(self):
        return self.address
