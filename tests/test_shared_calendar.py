from contextlib import contextmanager
import json
import pytest
from src import shared_calendar as shared, booking_store as store, auto_booking
from datetime import date


def activate(tmp_path):
    (tmp_path/'shared-calendar.json').write_text(json.dumps({'enabled':True,'url':'https://calendar.example'}))


def test_unconfigured_calendar_keeps_existing_local_policy(tmp_path):
    store.set_blocked(tmp_path,'2026-12-19',True)
    shared.sync(tmp_path)
    with shared.lease(tmp_path,'2026-12-12'):
        pass
    assert store.calendar(tmp_path)['blocked_dates']==['2026-12-19']


def test_remote_policy_is_authoritative_and_invalid_data_keeps_cache(tmp_path,monkeypatch):
    activate(tmp_path)
    store.set_blocked(tmp_path,'2026-12-12',True)
    monkeypatch.setattr(shared,'_request',lambda directory,payload=None:{'blocked_dates':['2026-12-19','2026-12-20']})
    shared.sync(tmp_path)
    assert store.calendar(tmp_path)['blocked_dates']==['2026-12-19','2026-12-20']
    monkeypatch.setattr(shared,'_request',lambda directory,payload=None:{'blocked_dates':['not-a-date']})
    with pytest.raises(shared.SyncError): shared.sync(tmp_path)
    assert store.calendar(tmp_path)['blocked_dates']==['2026-12-19','2026-12-20']


def test_service_failure_does_not_expose_credentials(tmp_path,monkeypatch):
    activate(tmp_path)
    class Backend:
        def get_password(self,*args):
            return json.dumps({'url':'https://calendar.example','agent_key':'secret1','dispatch_token':'secret2'})
    monkeypatch.setattr(shared,'backend',lambda:Backend())
    def broken(*args,**kwargs):raise RuntimeError('secret1 secret2')
    monkeypatch.setattr(shared.requests,'request',broken)
    with pytest.raises(shared.SyncError) as exc: shared._request(tmp_path)
    assert 'secret1' not in str(exc.value) and 'secret2' not in str(exc.value)


def test_ng_changed_on_shared_site_stops_final_submission(tmp_path,monkeypatch):
    store.configure(tmp_path,enabled=True)
    opening={'date':'2026-12-12','court':'A面','slot':'9:00〜11:00'}
    monkeypatch.setattr(auto_booking,'today_jst',lambda:date(2026,12,8))
    def sync(directory,**kwargs):
        with store.connect(directory) as db:db.execute("INSERT INTO blocked_dates VALUES ('2026-12-12')")
    monkeypatch.setattr(shared,'sync',sync)
    @contextmanager
    def lease(*args):yield
    monkeypatch.setattr(shared,'lease',lease)
    with pytest.raises(auto_booking.BookingError,match='予約NG'):
        auto_booking.submit(None,tmp_path,opening,2400)
    assert store.calendar(tmp_path)['reservations']==[]


def test_remote_lease_cannot_be_skipped_when_policy_unreachable(tmp_path,monkeypatch):
    store.configure(tmp_path,enabled=True)
    def offline(*args,**kwargs):raise shared.SyncError('offline')
    monkeypatch.setattr(shared,'sync',offline)
    with pytest.raises(shared.SyncError):
        auto_booking.submit(None,tmp_path,{'date':'2026-12-12'},2400)
    assert store.calendar(tmp_path)['reservations']==[]
