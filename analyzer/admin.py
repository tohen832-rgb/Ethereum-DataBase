from django.contrib import admin
from .models import WalletRecord


@admin.register(WalletRecord)
class WalletRecordAdmin(admin.ModelAdmin):
    list_display = ['address', 'source', 'type', 'tier', 'review', 'freq_cycle', 'freq_tier', 'has_tc', 'purity', 'tx_in_period', 'balance', 'created_at']
    list_filter = ['source', 'type', 'tier', 'review', 'freq_cycle', 'freq_tier', 'purity']
    search_fields = ['address']
    list_per_page = 50
