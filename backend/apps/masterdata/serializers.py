from decimal import Decimal

from rest_framework import serializers

from .models import (
    BrandGrossEarningRate,
    BrandSalePeriod,
    BrandUploadConfig,
    BusinessType,
    Dealer,
    DealerBrand,
    DimBrand,
    GrossEarningBasis,
)


class DimBrandSerializer(serializers.ModelSerializer):
    class Meta:
        model = DimBrand
        fields = ["brand_code", "brand_name"]


class BrandUploadConfigSerializer(serializers.ModelSerializer):
    brand_code = serializers.CharField(source="brand.brand_code")

    class Meta:
        model = BrandUploadConfig
        fields = ["brand_code", "product_line", "document_type", "name"]


class BrandGrossEarningRateSerializer(serializers.ModelSerializer):
    brand_code = serializers.CharField(source="brand.brand_code")

    class Meta:
        model = BrandGrossEarningRate
        fields = ["rate_id", "brand_code", "start_date", "end_date", "percentage", "basis"]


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
    basis = serializers.ChoiceField(
        choices=GrossEarningBasis.choices, required=False, default=GrossEarningBasis.MRP
    )

    def validate(self, data):
        if data.get("end_date") is not None and data["end_date"] < data["start_date"]:
            raise serializers.ValidationError("end_date must be on or after start_date")
        return data


class BrandSalePeriodSerializer(serializers.ModelSerializer):
    """Read + write for one configured selling window.

    brand_code is write_only and re-injected in to_representation: the
    model has no `brand_code` attribute (it's on the related DimBrand),
    and a plain source="brand.brand_code" would be read-only, which this
    serializer can't be -- unlike gross-earning rates, there is no
    separate request serializer, because there is no overlap plan to
    negotiate.

    brand is write-once. Moving a window to a different brand would have
    to bust two brands' analytics caches, and the row is cheap enough to
    delete and recreate, so the field is ignored on update rather than
    rejected -- a client echoing the whole row back on a PATCH shouldn't
    get a confusing error.
    """

    brand_code = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = BrandSalePeriod
        fields = [
            "sale_period_id",
            "brand_code",
            "season_label",
            "sale_period",
            "start_date",
            "end_date",
        ]
        read_only_fields = ["sale_period_id"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["brand_code"] = instance.brand.brand_code
        return data

    def validate_season_label(self, value):
        # Normalised before the length check so "ss26 " is accepted as
        # SS26 rather than rejected for being five characters. Equality
        # matching against the Dashboard dropdown only works if what's
        # stored is exactly what's offered.
        label = value.strip().upper()
        if len(label) != 4:
            raise serializers.ValidationError("season_label must be exactly 4 characters")
        return label

    def validate(self, data):
        if self.instance is None:
            brand_code = data.get("brand_code")
            if not brand_code:
                raise serializers.ValidationError({"brand_code": "This field is required."})
            brand = DimBrand.objects.filter(brand_code=brand_code.upper(), active=True).first()
            if brand is None:
                raise serializers.ValidationError(
                    {"brand_code": f"unknown or inactive brand: {brand_code}"}
                )
            self._brand = brand

        start = data.get("start_date", getattr(self.instance, "start_date", None))
        end = data.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError("end_date must be on or after start_date")
        return data

    def create(self, validated_data):
        validated_data.pop("brand_code", None)
        return BrandSalePeriod.objects.create(brand=self._brand, **validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("brand_code", None)  # write-once, see the class docstring
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance


class DealerBrandSerializer(serializers.Serializer):
    brand_code = serializers.SlugRelatedField(
        source="brand", slug_field="brand_code", queryset=DimBrand.objects.all()
    )
    business_type = serializers.ChoiceField(choices=BusinessType.choices)


class DealerSerializer(serializers.ModelSerializer):
    """One dealer and its business type per brand.

    brand_types is replaced whole on write when sent: the form always
    sends every brand it shows, and a brand left out means the dealer no
    longer carries it. Omitted entirely (a partial update of, say, the
    mobile number), the links are left alone.
    """

    brand_types = DealerBrandSerializer(many=True, required=False)

    class Meta:
        model = Dealer
        fields = [
            "dealer_id",
            "name",
            "erp_name",
            "match_name",
            "city",
            "mobile",
            "gst_no",
            "address",
            "dealer_code",
            "brand_types",
            "updated_at",
        ]
        read_only_fields = ["match_name", "updated_at"]

    def validate(self, attrs):
        name = attrs.get("name", getattr(self.instance, "name", None))
        if not name or not name.strip():
            raise serializers.ValidationError({"name": "Name is required."})
        erp_name = attrs.get("erp_name", getattr(self.instance, "erp_name", None))
        match_name = Dealer.match_name_for(name, erp_name)
        clash = Dealer.objects.filter(match_name=match_name)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            field = "erp_name" if erp_name else "name"
            raise serializers.ValidationError(
                {field: f"Another dealer is already listed as {match_name}."}
            )
        brands = [link["brand"].brand_code for link in attrs.get("brand_types", [])]
        if len(brands) != len(set(brands)):
            raise serializers.ValidationError({"brand_types": "A brand is listed twice."})
        return attrs

    def _save_brand_types(self, dealer, links):
        if links is None:
            return
        dealer.brand_types.all().delete()
        DealerBrand.objects.bulk_create(
            DealerBrand(dealer=dealer, brand=link["brand"], business_type=link["business_type"])
            for link in links
        )

    def create(self, validated_data):
        links = validated_data.pop("brand_types", [])
        dealer = Dealer.objects.create(**validated_data)
        self._save_brand_types(dealer, links)
        return dealer

    def update(self, instance, validated_data):
        links = validated_data.pop("brand_types", None)
        dealer = super().update(instance, validated_data)
        self._save_brand_types(dealer, links)
        return dealer
