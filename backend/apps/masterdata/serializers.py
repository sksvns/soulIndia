from decimal import Decimal

from rest_framework import serializers

from .models import BrandGrossEarningRate, BrandUploadConfig, DimBrand


class DimBrandSerializer(serializers.ModelSerializer):
    class Meta:
        model = DimBrand
        fields = ["brand_code", "brand_name"]


class BrandUploadConfigSerializer(serializers.ModelSerializer):
    brand_code = serializers.CharField(source="brand.brand_code")

    class Meta:
        model = BrandUploadConfig
        fields = ["brand_code", "product_line", "name"]


class BrandGrossEarningRateSerializer(serializers.ModelSerializer):
    brand_code = serializers.CharField(source="brand.brand_code")

    class Meta:
        model = BrandGrossEarningRate
        fields = ["rate_id", "brand_code", "start_date", "end_date", "percentage"]


class GrossEarningRateChangeRequestSerializer(serializers.Serializer):
    """Shared by both the preview and apply endpoints -- rate_id present
    means editing that existing period, absent means a brand-new one."""

    brand_code = serializers.CharField()
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True, default=None)
    percentage = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=Decimal("0"), max_value=Decimal("100")
    )
    rate_id = serializers.IntegerField(required=False, allow_null=True, default=None)

    def validate(self, data):
        if data.get("end_date") is not None and data["end_date"] < data["start_date"]:
            raise serializers.ValidationError("end_date must be on or after start_date")
        return data
