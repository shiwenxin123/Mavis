import marvis


def test_version_is_v3():
    assert marvis.__version__ == "3.0.0"


def test_core_still_importable():
    import marvis.core

    assert marvis.core.search  # 现有 API 未被破坏
