from django.test import TestCase

from core.testing import gql, make_user
from wastemanager.models import CollectionRecord, ProjectArea, Registration

CREATE_REG = '''mutation($t:String!,$a:Int!,$uid:String){ createRegistration(entityType:$t, areaId:$a, ownerName:"Asha",
  district:"Dodoma Urban", ward:"Uhuru", village:"Kati", latitude:-6.1, longitude:35.7, wasteBinPresent:"yes", uid:$uid)
  { success registration { id entityType entityTypeLabel effectiveMonthlyFee } } }'''


class WasteManagerTests(TestCase):
    def setUp(self):
        self.area = ProjectArea.objects.create(name='Chamwino', monthly_fee=5000)
        self.worker = make_user('worker', 'worker', self.area)
        self.admin = make_user('admin', 'admin')

    def test_registration_validates_entity_type_and_returns_raw_code(self):
        self.assertIn('Unknown entity type', gql(CREATE_REG, self.worker, t='spaceship', a=self.area.id).errors[0])
        reg = gql(CREATE_REG, self.worker, t='household', a=self.area.id).data['createRegistration']['registration']
        self.assertEqual((reg['entityType'], reg['entityTypeLabel'], reg['effectiveMonthlyFee']), ('household', 'Household', 5000.0))

    def test_create_registration_is_idempotent_on_uid(self):
        uid = '4b1c8a4e-7d0c-4c1e-9d8a-2f1f6f0f3b11'
        a = gql(CREATE_REG, self.worker, t='shop', a=self.area.id, uid=uid).data['createRegistration']['registration']['id']
        b = gql(CREATE_REG, self.worker, t='shop', a=self.area.id, uid=uid).data['createRegistration']['registration']['id']
        self.assertEqual(a, b)
        self.assertEqual(Registration.objects.count(), 1)

    def test_log_collection_rejects_bad_status(self):
        q = 'mutation($a:Int!,$s:String!){ logCollection(areaId:$a, status:$s, amountCollected:100){ success collection { status } } }'
        self.assertTrue(gql(q, self.worker, a=self.area.id, s='teleported').errors)
        r = gql(q, self.worker, a=self.area.id, s='collected and paid')
        self.assertEqual(r.data['logCollection']['collection']['status'], 'collected and paid')

    def test_area_admin_crud(self):
        save = 'mutation($n:String!,$f:Float!,$id:Int){ saveProjectArea(id:$id, name:$n, monthlyFee:$f){ area { id name monthlyFee } } }'
        self.assertTrue(gql(save, self.worker, n='Kisasa', f=4000).errors)
        area = gql(save, self.admin, n='Kisasa', f=4000).data['saveProjectArea']['area']
        self.assertEqual(float(area['monthlyFee']), 4000)
        self.assertIn('already exists', gql(save, self.admin, n='chamwino', f=1).errors[0])
        delete = 'mutation($id:Int!){ deleteProjectArea(id:$id){ success } }'
        self.assertTrue(gql(delete, self.admin, id=int(area['id'])).data['deleteProjectArea']['success'])
        Registration.objects.create(owner_name='x', district='d', ward='w', village='v', waste_bin_present='no',
                                    latitude=0, longitude=0, area=self.area)
        self.assertIn('cannot be deleted', gql(delete, self.admin, id=self.area.id).errors[0])

    def test_update_registration_fee_override(self):
        reg = Registration.objects.create(owner_name='x', district='d', ward='w', village='v', waste_bin_present='no',
                                          latitude=0, longitude=0, area=self.area, number_of_units=3)
        q = 'mutation($id:Int!,$i:RegistrationInput!){ updateRegistration(id:$id, input:$i){ registration { monthlyFeeOverride effectiveMonthlyFee } } }'
        self.assertTrue(gql(q, self.worker, id=reg.id, i={'ownerName': 'y'}).errors)
        r = gql(q, self.admin, id=reg.id, i={'monthlyFeeOverride': 2500.5})
        self.assertFalse(r.errors, r.errors)
        self.assertEqual(r.data['updateRegistration']['registration']['effectiveMonthlyFee'], 7501.5)
        r = gql(q, self.admin, id=reg.id, i={'clearFeeOverride': True})
        self.assertIsNone(r.data['updateRegistration']['registration']['monthlyFeeOverride'])

    def test_dashboard_summary(self):
        reg = Registration.objects.create(owner_name='x', district='d', ward='w', village='v', waste_bin_present='no',
                                          latitude=0, longitude=0, area=self.area, number_of_units=2)
        from django.utils import timezone
        CollectionRecord.objects.create(worker=self.worker, area=self.area, registration=reg,
                                        timestamp=timezone.now(), status='collected', amount_collected=5000)
        q = '{ dashboardSummary { totalRegistrations visits expectedAmount collectedAmount collectionRate activeWorkers trend { visits } areas { areaName rate } registrationsByType { key count } } }'
        self.assertTrue(gql(q, self.worker).errors)
        d = gql(q, self.admin).data['dashboardSummary']
        self.assertEqual((d['totalRegistrations'], d['visits'], d['activeWorkers']), (1, 1, 1))
        self.assertEqual((d['expectedAmount'], d['collectedAmount'], d['collectionRate']), (10000.0, 5000.0, 50.0))
        self.assertEqual(sum(p['visits'] for p in d['trend']), 1)


class CollectionRadiusTests(TestCase):
    LOG = '''mutation($a:Int!,$r:Int,$lat:Float,$lng:Float){ logCollection(areaId:$a, registrationId:$r, status:"collected",
        amountCollected:5000, latitude:$lat, longitude:$lng){ success } }'''
    CONFIG = '{ appSettings { defaultCollectionRadiusMeters } getAllAreas { id collectionRadiusMeters effectiveCollectionRadiusMeters } }'

    def setUp(self):
        self.area = ProjectArea.objects.create(name='Chamwino', monthly_fee=5000)
        self.worker = make_user('worker', 'worker', self.area)
        self.admin = make_user('admin', 'admin')
        self.reg = Registration.objects.create(owner_name='Asha', district='d', ward='w', village='v', waste_bin_present='yes',
                                               latitude=-6.15000, longitude=35.75000, area=self.area)

    def area_cfg(self, user):
        d = gql(self.CONFIG, user).data
        return d['appSettings']['defaultCollectionRadiusMeters'], d['getAllAreas'][0]

    def test_default_is_100_and_areas_inherit_it(self):
        default, area = self.area_cfg(self.worker)
        self.assertEqual(default, 100)
        self.assertEqual((area['collectionRadiusMeters'], area['effectiveCollectionRadiusMeters']), (None, 100))

    def test_only_admin_changes_default_and_areas_follow(self):
        q = 'mutation($m:Int){ updateAppSettings(defaultCollectionRadiusMeters:$m){ appSettings { defaultCollectionRadiusMeters } } }'
        self.assertTrue(gql(q, self.worker, m=250).errors)
        self.assertIn('between 10 and 5000', gql(q, self.admin, m=5).errors[0])
        self.assertFalse(gql(q, self.admin, m=250).errors)
        self.assertEqual(self.area_cfg(self.worker)[1]['effectiveCollectionRadiusMeters'], 250)

    def test_area_override_set_and_cleared(self):
        q = 'mutation($id:Int,$r:Int,$c:Boolean){ saveProjectArea(id:$id, name:"Chamwino", monthlyFee:5000, collectionRadiusMeters:$r, clearCollectionRadius:$c){ area { effectiveCollectionRadiusMeters } } }'
        r = gql(q, self.admin, id=self.area.id, r=40)
        self.assertEqual(r.data['saveProjectArea']['area']['effectiveCollectionRadiusMeters'], 40)
        # saving without the radius arg keeps the override
        self.assertEqual(gql(q, self.admin, id=self.area.id).data['saveProjectArea']['area']['effectiveCollectionRadiusMeters'], 40)
        self.assertEqual(gql(q, self.admin, id=self.area.id, c=True).data['saveProjectArea']['area']['effectiveCollectionRadiusMeters'], 100)

    def test_server_rejects_collection_outside_radius(self):
        # ~0.002° latitude ≈ 222 m away
        r = gql(self.LOG, self.worker, a=self.area.id, r=self.reg.id, lat=-6.152, lng=35.75)
        self.assertIn('Too far away (222 m)', r.errors[0])
        self.assertIn('within 100 m', r.errors[0])
        self.assertEqual(CollectionRecord.objects.count(), 0)

    def test_area_override_allows_wider_radius_and_distance_is_stored(self):
        self.area.collection_radius_meters = 300
        self.area.save()
        r = gql(self.LOG, self.worker, a=self.area.id, r=self.reg.id, lat=-6.152, lng=35.75)
        self.assertTrue(r.data['logCollection']['success'], r.errors)
        rec = CollectionRecord.objects.get()
        self.assertAlmostEqual(rec.distance_meters, 222.4, delta=1)
        self.assertEqual((rec.worker_latitude, rec.worker_longitude), (-6.152, 35.75))

    def test_older_apps_without_gps_still_accepted(self):
        r = gql(self.LOG, self.worker, a=self.area.id, r=self.reg.id)
        self.assertTrue(r.data['logCollection']['success'])
        self.assertIsNone(CollectionRecord.objects.get().distance_meters)


class MapQueryTests(TestCase):
    """Admin portal map: premises with GPS, and recent collections with the worker's position."""
    REGS = 'query($a:Int){ mapRegistrations(areaId:$a){ id ownerName latitude longitude lastCollectionStatus area { id } } }'
    COLS = 'query($a:Int,$d:Int){ mapCollections(areaId:$a, days:$d){ id workerLatitude workerLongitude distanceMeters } }'

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        self.a1 = ProjectArea.objects.create(name='A1', monthly_fee=5000)
        self.a2 = ProjectArea.objects.create(name='A2', monthly_fee=5000)
        self.admin = make_user('admin', 'admin')
        self.worker = make_user('worker', 'worker', self.a1)
        mk = lambda name, area, lat, lng: Registration.objects.create(  # noqa: E731
            owner_name=name, district='d', ward='w', village='v', waste_bin_present='yes',
            latitude=lat, longitude=lng, area=area)
        self.r1 = mk('Asha', self.a1, -6.15, 35.75)
        mk('NoGps', self.a1, 0, 0)
        mk('Other', self.a2, -6.2, 35.8)
        now = timezone.now()
        log = lambda when, lat: CollectionRecord.objects.create(  # noqa: E731
            worker=self.worker, registration=self.r1, area=self.a1, timestamp=when, status='collected',
            worker_latitude=lat, worker_longitude=35.75 if lat else None, distance_meters=12 if lat else None)
        self.recent = log(now - timedelta(days=1), -6.1501)
        log(now - timedelta(days=30), -6.1502)   # too old for the default 7 days
        log(now - timedelta(days=1), None)       # no GPS (older app version)

    def test_registrations_skip_missing_gps_and_filter_by_area(self):
        res = gql(self.REGS, self.admin)
        self.assertFalse(res.errors)
        self.assertEqual(sorted(r['ownerName'] for r in res.data['mapRegistrations']), ['Asha', 'Other'])
        res = gql(self.REGS, self.admin, a=self.a1.id)
        self.assertEqual([r['ownerName'] for r in res.data['mapRegistrations']], ['Asha'])

    def test_collections_only_recent_with_gps(self):
        res = gql(self.COLS, self.admin, a=self.a1.id)
        self.assertFalse(res.errors)
        self.assertEqual([c['id'] for c in res.data['mapCollections']], [str(self.recent.id)])
        self.assertEqual(len(gql(self.COLS, self.admin, a=self.a1.id, d=60).data['mapCollections']), 2)

    def test_workers_cannot_use_admin_map(self):
        self.assertTrue(gql(self.REGS, self.worker).errors)
        self.assertTrue(gql(self.COLS, self.worker).errors)
