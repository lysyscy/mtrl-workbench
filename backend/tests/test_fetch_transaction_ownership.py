from app.mod02_i8.models import RunRecord

def test_fetch_transaction_model_remains_available():
    assert RunRecord.__tablename__ == 'run_record'
