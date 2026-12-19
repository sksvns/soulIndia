import dataclasses
import decimal
import zipfile

from django.db import connection
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analytics import cache as analytics_cache

from .dealer_import import import_dealers
from .gross_earning_rates import apply_period_change, plan_period_change
from .models import (
    BrandGrossEarningRate,
    BrandSalePeriod,
    BrandUploadConfig,
    Dealer,
    DimBrand,
    PartyType,
)
from .serializers import (
    BrandGrossEarningRateSerializer,
    BrandSalePeriodSerializer,
    BrandUploadConfigSerializer,
    DealerSerializer,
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
            brand,
            data["start_date"],
            data["end_date"],
            data["percentage"],
            rate_id=data["rate_id"],
            basis=data["basis"],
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
            brand,
            data["start_date"],
            data["end_date"],
            data["percentage"],
            rate_id=data["rate_id"],
            basis=data["basis"],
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


class SalePeriodListView(APIView):
    """Configured selling windows -- the Setup screen's second table.

    Same optional-brand convention as the gross-earning list: omitted
    brand_code means every active brand, so the page shows what's stored
    the moment it opens.

    No preview/plan endpoint pair here, unlike gross-earning rates:
    windows are allowed to overlap, so saving one has no side effects on
    any other and there is nothing to confirm (see
    masterdata.models.BrandSalePeriod).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        brand_code = request.query_params.get("brand_code", "")
        periods = BrandSalePeriod.objects.select_related("brand")
        if brand_code:
            periods = periods.filter(brand=_resolve_brand(brand_code))
        else:
            periods = periods.filter(brand__active=True)
        periods = periods.order_by("brand__brand_code", "start_date", "season_label")
        return Response({"periods": BrandSalePeriodSerializer(periods, many=True).data})

    def post(self, request):
        serializer = BrandSalePeriodSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        period = serializer.save()
        analytics_cache.bust(period.brand_id)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class SalePeriodDetailView(APIView):
    """Editing or deleting one window. Both bust the brand's analytics
    cache -- the Dashboard reads these windows live at query time, so a
    date change has to be visible immediately rather than up to the 900s
    TTL later. refresh_all() is deliberately NOT called: no materialized
    view contains anything derived from these windows, same as for
    gross-earning rates."""

    permission_classes = [IsAuthenticated]

    def patch(self, request, sale_period_id):
        period = get_object_or_404(BrandSalePeriod, sale_period_id=sale_period_id)
        serializer = BrandSalePeriodSerializer(period, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        analytics_cache.bust(period.brand_id)
        return Response(serializer.data)

    def delete(self, request, sale_period_id):
        period = get_object_or_404(BrandSalePeriod, sale_period_id=sale_period_id)
        brand_id = period.brand_id
        period.delete()
        analytics_cache.bust(brand_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


DEALER_PAGE_SIZES = {"10": 10, "20": 20, "50": 50, "100": 100}


def _bust_every_brand():
    """A dealer's business type feeds the Sales section's Business Type
    filter, whichever brand's cached figures it appears in -- cheap
    (one counter per brand), so every brand rather than working out
    which."""
    for brand_id in DimBrand.objects.values_list("brand_id", flat=True):
        analytics_cache.bust(brand_id)


class DealerListView(APIView):
    """The dealer master (client request, 5 Dec): a searchable, paged
    list, and adding a dealer. Any logged-in user, like the rest of
    Setup."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        dealers = Dealer.objects.prefetch_related("brand_types__brand")
        search = request.query_params.get("search", "").strip()
        if search:
            dealers = dealers.filter(
                Q(name__icontains=search)
                | Q(erp_name__icontains=search)
                | Q(city__icontains=search)
                | Q(mobile__icontains=search)
                | Q(dealer_code__icontains=search)
            )
        brand_code = request.query_params.get("brand_code", "")
        if brand_code:
            dealers = dealers.filter(brand_types__brand__brand_code=brand_code.upper())
        business_type = request.query_params.get("business_type", "")
        if business_type:
            dealers = dealers.filter(brand_types__business_type=business_type.upper())
        dealers = dealers.distinct().order_by("name")

        page_size = DEALER_PAGE_SIZES.get(request.query_params.get("page_size", "20"), 20)
        try:
            page = max(1, int(request.query_params.get("page", "1")))
        except ValueError:
            page = 1
        total = dealers.count()
        rows = dealers[(page - 1) * page_size : page * page_size]
        return Response({"count": total, "results": DealerSerializer(rows, many=True).data})

    def post(self, request):
        serializer = DealerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        _bust_every_brand()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class DealerDetailView(APIView):
    """Editing a dealer, or deleting one -- the client's way to remove
    duplicates (20 Dec). Deleting takes its brand types with it; a retailer
    it covered reads "Not in dealer list" in the Sales filter until a
    dealer covers it again. Re-importing a list that still has the dealer
    brings it back."""

    permission_classes = [IsAuthenticated]

    def delete(self, request, dealer_id):
        get_object_or_404(Dealer, dealer_id=dealer_id).delete()
        _bust_every_brand()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request, dealer_id):
        dealer = get_object_or_404(Dealer, dealer_id=dealer_id)
        serializer = DealerSerializer(dealer, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        _bust_every_brand()
        return Response(serializer.data)


class DealerImportView(APIView):
    """Upload of the client's dealer list. Updates by name, never
    duplicates, and a blank cell never erases what is stored -- see
    apps.masterdata.dealer_import."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None or not upload.name.lower().endswith((".xlsx", ".xlsm")):
            return Response(
                {"detail": "Upload the dealer list as an .xlsx file."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            result = import_dealers(upload)
        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        _bust_every_brand()
        return Response(result.as_dict())


class UnlistedRetailersView(APIView):
    """Retailers the sales register has billed who are not on the dealer
    list -- loaded all the same, and listed here so the gap is visible
    rather than closed silently by inventing dealers."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT pt.party_name,
                       MIN(pt.city) AS city,
                       ARRAY_AGG(DISTINCT b.brand_code ORDER BY b.brand_code) AS brands,
                       COALESCE(SUM(f.quantity) FILTER (WHERE NOT f.is_return), 0) AS quantity
                FROM dim_party pt
                JOIN dim_brand b ON b.brand_id = pt.brand_id
                LEFT JOIN fact_secondary f ON f.party_id = pt.party_id
                WHERE pt.party_type = %s
                  AND NOT EXISTS (SELECT 1 FROM dim_dealer d WHERE d.match_name = pt.party_name)
                GROUP BY pt.party_name
                ORDER BY quantity DESC, pt.party_name
                """,
                [PartyType.RETAILER],
            )
            columns = [col[0] for col in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        return Response({"results": rows})
