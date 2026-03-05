import csv
import threading
from django.db.models import Count
from django.http import HttpResponse
from django.views.generic import TemplateView
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from .models import WalletRecord
from .serializers import WalletRecordSerializer
from .services import fetch_and_store_wallets, _fetch_progress, refresh_all_token_counts, _token_progress


class WalletPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'   # ?page_size=10|20|50|100
    max_page_size = 100


class IndexView(TemplateView):
    template_name = 'index.html'


class WalletRecordViewSet(viewsets.ModelViewSet):
    queryset = WalletRecord.objects.all()
    serializer_class = WalletRecordSerializer
    pagination_class = WalletPagination

    def get_queryset(self):
        queryset = WalletRecord.objects.all()
        params = self.request.query_params

        filters = {}
        if params.get('source'):
            filters['source'] = params['source']
        if params.get('type'):
            filters['type'] = params['type']
        if params.get('tier'):
            filters['tier'] = params['tier']
        if params.get('review'):
            filters['review'] = params['review']
        if params.get('freq_cycle'):
            filters['freq_cycle'] = params['freq_cycle']
        if params.get('freq_tier'):
            filters['freq_tier'] = params['freq_tier']
        if params.get('purity'):
            filters['purity'] = params['purity']
        if params.get('has_tc'):
            val = params['has_tc']
            if val == 'Yes':
                filters['has_tc'] = True
            elif val == 'No':
                filters['has_tc'] = False
        if params.get('reviewer'):
            filters['reviewer'] = params['reviewer']

        if filters:
            queryset = queryset.filter(**filters)
        return queryset

    @action(detail=False, methods=['get'])
    def filter_counts(self, request):
        qs = WalletRecord.objects.all()
        counts = {}
        for field in ['source', 'type', 'tier', 'review', 'freq_cycle', 'freq_tier', 'purity']:
            values = qs.values(field).annotate(count=Count('id'))
            counts[field] = {item[field]: item['count'] for item in values}
        counts['has_tc'] = {
            'Yes': qs.filter(has_tc=True).count(),
            'No': qs.filter(has_tc=False).count(),
        }
        counts['total'] = qs.count()
        return Response(counts)

    @action(detail=False, methods=['post'])
    def fetch(self, request):
        records, added, updated, updated_ids, error = fetch_and_store_wallets()
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(records, many=True)
        return Response({
            'records': serializer.data,
            'count': len(records),
            'added': added,
            'updated': updated,
            'updated_ids': updated_ids,
        })

    @action(detail=False, methods=['get'])
    def fetch_progress(self, request):
        return Response(_fetch_progress)

    @action(detail=False, methods=['post'])
    def refresh_tokens(self, request):
        if _token_progress.get('running'):
            return Response({'error': 'Already running'}, status=status.HTTP_400_BAD_REQUEST)
        threading.Thread(target=refresh_all_token_counts, daemon=True).start()
        return Response({'status': 'started'})

    @action(detail=False, methods=['get'])
    def refresh_tokens_progress(self, request):
        return Response(_token_progress)

    @action(detail=False, methods=['get'], pagination_class=None)
    def export_csv(self, request):
        queryset = self.get_queryset()

        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="wallet_records.csv"'

        writer = csv.writer(response)
        writer.writerow([
            'Address', 'Data Source', 'Client Type', 'Client Tier', 'Review',
            'Freq Cycle', 'Freq Tier', 'Purity', 'Funded By', 'Total Amount',
            'Token Count', 'Has TC', 'TX in Period', 'Wallet Created',
            'Collection Date', 'Update Time', 'Reviewer'
        ])

        for record in queryset:
            writer.writerow([
                record.address,
                record.source,
                record.type,
                record.tier,
                record.review,
                record.freq_cycle,
                record.freq_tier,
                record.purity,
                record.funded_by,
                record.balance,
                record.token_count,
                'Yes' if record.has_tc else 'No',
                record.tx_in_period,
                record.wallet_created or '',
                record.collection_date or '',
                record.updated_at.strftime('%m-%d | %H:%M') if record.updated_at else '',
                record.get_reviewer_display(),
            ])

        return response
