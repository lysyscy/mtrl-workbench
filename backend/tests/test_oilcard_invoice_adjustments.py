"""Whole invoice corrections and linked follow-ups through real API/history."""


from tests.test_oilcard_archives import scene as scene


def allocation(account, amount):
    return {'project_id': account['project_id'], 'account_id': account['id'], 'amount': amount}


def correct(client, row, allocations, **values):
    fields = {key: row[key] for key in ('invoice_no', 'invoice_date', 'amount', 'card_no', 'version')}
    return client.put(f"/api/m13/invoices/{row['id']}/correct", json={**fields, 'allocations': allocations, 'note': '合成票面补正依据', **values})


def allocate(client, row, allocations):
    return client.put(f"/api/m13/invoices/{row['id']}/allocations", json={'version': row['version'], 'allocations': allocations})


def credit(client, red, original, account, amount=None):
    fields = {key: red[key] for key in ('invoice_no', 'invoice_date', 'amount', 'card_no', 'version')}
    if amount is not None:
        fields['amount'] = amount
    return client.post(f"/api/m13/invoices/{red['id']}/credit", json={**fields,
        'related_invoice_id': original['id'], 'note': '实际收到合成红票', 'allocations': [allocation(account, fields['amount'])]})
