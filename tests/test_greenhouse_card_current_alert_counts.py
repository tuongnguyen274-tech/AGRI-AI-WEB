"""Current issue count for the greenhouse selector; SQLite isolated test."""
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database import Base, User, Greenhouse
from operations import Alert
from app import list_greenhouses


def test_current_alert_counts_scoped_to_greenhouse_and_owner():
    engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        a=User(name='A',email='a@example.test',password_hash='x')
        b=User(name='B',email='b@example.test',password_hash='x')
        db.add_all([a,b]);db.flush()
        g1=Greenhouse(owner_id=a.id,name='Real A',location='x',crop='y',is_simulator=False)
        g2=Greenhouse(owner_id=b.id,name='Real B',location='x',crop='y',is_simulator=False)
        db.add_all([g1,g2]);db.flush()
        def al(g,fp,status):
            return Alert(greenhouse_id=g.id,fingerprint=fp,lifecycle=status,metric='air_temp_c',message='test',severity='warning',source='REAL')
        db.add_all([al(g1,'hot','active'),al(g1,'hot','acknowledged'),al(g1,'dry','acknowledged'),
                    al(g1,'old','resolved'),al(g2,'private','active')]);db.commit()
        result=list_greenhouses(user=a,db=db)
        counts={g['name']:g['current_alert_count'] for g in result['greenhouses']}
        assert counts['Real A']==2,counts
        assert all(g['name'] != 'Real B' for g in result['greenhouses'])
        assert counts['IoT Gateway Simulator']==0
    engine.dispose()
