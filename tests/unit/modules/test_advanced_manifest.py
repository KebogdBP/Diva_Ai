from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import ResourceClass
from diva.modules.advanced.manifest import advanced_capabilities


def test_advanced_manifest_has_independent_feature_flags_and_usage_units() -> None:
    capabilities = advanced_capabilities(
        ocr_enabled=True,
        document_ai_enabled=False,
        image_ai_enabled=True,
    )
    by_id = {item.id: item for item in capabilities}

    assert len(by_id) == 12
    assert by_id["advanced.ocr"].enabled
    assert not by_id["advanced.compare"].enabled
    assert by_id["advanced.generate"].enabled
    assert by_id["advanced.generate"].resource_class is ResourceClass.EXTERNAL_AI
    assert by_id["advanced.ocr"].output_kinds == (ArtifactKind.TEXT,)
    assert by_id["advanced.generate"].usage_unit == "generated_image"
