from app.mod09_fee import service

def test_fee_service_remains_available():
    assert callable(service.create_item)
