from photobooth.appconfig import AppConfig


def test_print_queue_overlay_defaults():
    appconfig = AppConfig()

    assert appconfig.print_queue_overlay.enabled is False
    assert appconfig.print_queue_overlay.position == "bottom-right"


def test_print_queue_overlay_in_schema():
    schema = AppConfig().get_schema()

    assert "print_queue_overlay" in schema["properties"]
