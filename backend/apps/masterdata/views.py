import dataclasses
import decimal

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analytics import cache as analytics_cache

from .gross_earning_rates import apply_period_change, plan_period_change
from .models import BrandGrossEarningRate, BrandUploadConfig, DimBrand
from .serializers import (
    BrandGrossEarningRateSerializer,
    BrandUploadConfigSerializer,
    DimBrandSerializer,
    GrossEarningRateChangeRequestSerializer,
)


class BrandListView(APIView):
    """Active brands, for the frontend's brand selector -- the one piece of
    filter-bar metadata that isn't itself an attribute_registry entry
    (brand is the tenant-scoping dimension every other filter/query is
    already keyed by, not one more optional filter)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        brands = DimBrand.objects.filter(active=True).order_by("brand_name")
        return Response({"brands": DimBrandSerializer(brands, many=True).data})


class UploadConfigListView(APIView):
    """Active (brand, product_line) pairs, for the upload screen's brand +
    product line selection -- a brand with more than one product line
    (e.g. a future womenswear file alongside an existing menswear one)
    needs the user to pick which mapping config applies, and that list
    must come from the database, never be hardcoded in the frontend."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        configs = BrandUploadConfig.objects.filter(active=True, brand__active=True).select_related(
            "brand"
        )
        return Response({"upload_configs": BrandUploadConfigSerializer(configs, many=True).data})


def _resolve_brand(brand_code: str) -> DimBrand:
    return get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)


def _json_safe(value):
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if hasattr(value, "isoformat"):  # date
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value)
    return value


def _plan_response(plan) -> Response:
    return Response(_json_safe(dataclasses.asdict(plan)))


class GrossEarningRateListView(APIView):
    """Gross-earning periods, oldest first -- the table the Setup page
    renders, and what an admin edits from.

    brand_code is optional: omitted means every active brand's periods
    together, so the page can show what's already stored the moment it
    opens rather than making the user pick a brand first to find out
    whether anything is configured at all (client feedback). Same
    optional-brand convention the analytics endpoints already use; each
    row carries its own brand_code, so a combined list stays readable.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        brand_code = request.query_params.get("brand_code", "")
        periods = BrandGrossEarningRate.objects.all()
        if brand_code:
            periods = periods.filter(brand=_resolve_brand(brand_code))
        else:
            periods = periods.filter(brand__active=True)
        periods = periods.order_by("brand__brand_code", "start_date")
        return Response({"periods": BrandGrossEarningRateSerializer(periods, many=True).data})


class GrossEarningRatePreviewView(APIView):
    """Dry run of submitting a period -- exactly which other periods
    would be truncated/split/deleted, with nothing actually written yet.
    Shown to the user as a confirmation before GrossEarningRateChangeView
    is called for real."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = GrossEarningRateChangeRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        brand = _resolve_brand(data["brand_code"])
        plan = plan_period_change(
            brand, data["start_date"], data["end_date"], data["percentage"], rate_id=data["rate_id"]
        )
        return _plan_response(plan)


class GrossEarningRateChangeView(APIView):
    """Actually applies a period submission -- recomputes the plan fresh
    (never trusts a client-supplied preview) and writes it in one
    transaction. rate_id in the body means editing that existing period;
    absent means a brand-new one."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = GrossEarningRateChangeRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        brand = _resolve_brand(data["brand_code"])
        plan = apply_period_change(
            brand, data["start_date"], data["end_date"], data["percentage"], rate_id=data["rate_id"]
        )
        analytics_cache.bust(brand.brand_id)
        return _plan_response(plan)


class GrossEarningRateDetailView(APIView):
    """Deleting one period never needs overlap resolution -- it just
    leaves a gap, which the Gross Earning calculation already falls back
    to the default rate for."""

    permission_classes = [IsAuthenticated]

    def delete(self, request, rate_id):
        period = get_object_or_404(BrandGrossEarningRate, rate_id=rate_id)
        brand_id = period.brand_id
        period.delete()
        analytics_cache.bust(brand_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
