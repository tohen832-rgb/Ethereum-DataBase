from rest_framework import serializers
from .models import WalletRecord


class WalletRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = WalletRecord
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']
