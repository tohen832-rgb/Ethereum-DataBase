from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import IndexView, WalletRecordViewSet

router = DefaultRouter()
router.register(r'wallets', WalletRecordViewSet)

urlpatterns = [
    path('', IndexView.as_view(), name='index'),
    path('api/', include(router.urls)),
]
