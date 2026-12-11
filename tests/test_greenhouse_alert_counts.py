"""The greenhouse picker counts current distinct issues without exposing other owners' alerts."""
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database import Base, User, Greenhouse
from operations import Alert
from app import list_greenhouses


def test_greenhouse_card_current_alerts_are_distinct_and_owner_scoped():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        users = [User(name=n, email=f'{n}@test.local', password_hash='x') for n in ('one', 'two')]
        db.add_all(users); db.flush()
        sim = Greenhouse(owner_id=users[0].id, name='Demo', is_simulator=True)
        real = Greenhouse(owner_id=users[0].id, name='Real', is_simulator=False)
        other = Greenhouse(owner_id=users[1].id, name='Other', is_simulator=False)
        db.add_all([sim, real, other]); db.flush()
        def alert(gh, key, lifecycle):
            return Alert(greenhouse_id=gh.id, fingerprint=key, metric='air_temperature',
                         severity='warning', message='Test', source='REAL', lifecycle=lifecycle)
        db.add_all([alert(real,'hot','active'), alert(real,'hot','acknowledged'),
                    alert(real,'cold','acknowledged'), alert(real,'old','resolved'),
                    alert(other,'private','active')]); db.commit()
        user_id = users[0].id
        result = list_greenhouses(user=users[0], db=db)
        counts = {g['name']: g['current_alert_count'] for g in result['greenhouses']}
        assert counts == {'Demo':0,'Real':2}
        assert all(g['name'] != 'Other' for g in result['greenhouses'])
    engine.dispose()
