"""Google Calendar-shaped persistent stand-in, for synthetic Controls journeys only."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

SCOPE = 'https://www.googleapis.com/auth/calendar.app.created'
CID = 'inventedruby@group.calendar.google.com'


class Missing(Exception):
    resp = SimpleNamespace(status=404)


class Call:
    def __init__(self, fn):
        self.fn = fn
        self.headers = {}
    def execute(self):
        return self.fn()


class Service:
    def __init__(self):
        self.path = Path(os.environ['HERMES_HOME']) / 'workspace' / 'stand-in-google.json'
        self.doc = json.loads(self.path.read_text()) if self.path.exists() else {'calendar': None, 'events': {}}
    def save(self):
        self.path.write_text(json.dumps(self.doc, sort_keys=True))
        self.path.chmod(0o600)
    def calendars(self):
        def insert(body):
            def act():
                self.doc['calendar'] = {'id': CID, **body}
                self.save()
                return self.doc['calendar']
            return Call(act)
        def get(calendarId):
            def act():
                if calendarId != CID or not self.doc['calendar']:
                    raise Missing()
                return dict(self.doc['calendar'])
            return Call(act)
        def delete(calendarId):
            def act():
                assert calendarId == CID and not self.doc['events']
                self.doc['calendar'] = None
                self.save()
            return Call(act)
        return SimpleNamespace(insert=insert, get=get, delete=delete)
    def events(self):
        def listing(calendarId, **kw):
            assert calendarId == CID
            return Call(lambda: {'items': list(self.doc['events'].values())[:kw.get('maxResults', 100)]})
        def get(calendarId, eventId):
            def act():
                assert calendarId == CID
                if eventId not in self.doc['events']:
                    raise Missing()
                return dict(self.doc['events'][eventId])
            return Call(act)
        def insert(calendarId, body, sendUpdates):
            def act():
                assert calendarId == CID and sendUpdates == 'none'
                self.doc['events'][body['id']] = {**body, 'etag': 'stand-in-revision', 'organizer': {'email': CID}}
                self.save()
                return dict(self.doc['events'][body['id']])
            return Call(act)
        def delete(calendarId, eventId, sendUpdates):
            def act():
                assert calendarId == CID and sendUpdates == 'none'
                self.doc['events'].pop(eventId, None)
                self.save()
            return Call(act)
        return SimpleNamespace(list=listing, get=get, insert=insert, delete=delete)


def service():
    return Service()
