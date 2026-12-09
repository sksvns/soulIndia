from django.db import migrations, models


def fold_new_sis_into_sis(apps, schema_editor):
    # The client, 9 Dec: "New SIS ignore kar do, call it SIS".
    apps.get_model("masterdata", "DealerBrand").objects.filter(business_type="NEW SIS").update(
        business_type="SIS"
    )


class Migration(migrations.Migration):
    dependencies = [("masterdata", "0006_dealer")]

    operations = [
        migrations.RunPython(fold_new_sis_into_sis, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="dealerbrand",
            name="business_type",
            field=models.CharField(
                choices=[("SIS", "SIS"), ("MBO", "MBO"), ("TOI", "TOI")], max_length=16
            ),
        ),
    ]
