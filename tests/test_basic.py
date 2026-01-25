def test_basic():
    assert True


def test_import_main():
    """Verify that we can import the package."""
    try:
        import src.main

        assert True
    except ImportError:
        assert False, "Could not import src.main"
