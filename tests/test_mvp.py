import copy
import http.client
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.domain import DROP_STATUSES, Problem, best_price, load_catalog, load_community, normalize_email, quote, version
from app.server import handler_for
from app.service import Service, password_hash, password_matches


def item(n=1, variant='nw-00', kind='sticker'):
    return {'variantId': variant, 'type': kind, 'quantity': n}


class MemoryMailer:
    channel = 'demo'
    def __init__(self):
        self.messages = []
    def send(self, email, token, origin, locale="en"):
        self.messages.append((email, token, origin))


class DomainTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()

    def test_official_order_and_exactly_fifteen(self):
        self.assertEqual([v['id'] for v in self.catalog['variants']], [f'nw-{i:02}' for i in range(15)])
        self.assertEqual(len({v["name"] for v in self.catalog["variants"]}), 15)

    def test_sticker_bundle_crosses_variants(self):
        q = quote([item(1,'nw-00'), item(2,'nw-01')],self.catalog)
        self.assertEqual(q['totalCents'],500)
        self.assertEqual(q['savingsCents'],100)
        self.assertIs(type(q['totalCents']),int)

    def test_pin_bundles_and_remainder(self):
        q = quote([item(5,kind='pin')],self.catalog)
        self.assertEqual(q['totalCents'],1800)

    def test_product_types_do_not_share_bundles(self):
        self.assertEqual(quote([item(2),item(1,kind='pin')],self.catalog)['totalCents'],800)

    def test_best_price_handles_overlapping_non_greedy_bundles(self):
        rule={'unitCents':300,'bundles':[{'quantity':3,'cents':500},{'quantity':4,'cents':700}]}
        self.assertEqual(best_price(6,rule)['cents'],1000)

    def test_expensive_bundle_does_not_override_cheaper_singles(self):
        self.assertEqual(best_price(3,{'unitCents':100,'bundles':[{'quantity':3,'cents':500}]})['cents'],300)

    def test_three_stickers_per_variant(self):
        quote([item(3)],self.catalog)
        with self.assertRaises(Problem):quote([item(4)],self.catalog)

    def test_fifteen_stickers_total(self):
        quote([item(3,f'nw-{n:02}') for n in range(5)],self.catalog)
        with self.assertRaises(Problem):quote([item(3,f'nw-{n:02}') for n in range(5)]+[item(1,'nw-05')],self.catalog)

    def test_five_pins_total(self):
        quote([item(5,kind='pin')],self.catalog)
        with self.assertRaises(Problem):quote([item(3,kind='pin'),item(3,'nw-01','pin')],self.catalog)

    def test_exact_30_dollars_passes_and_more_fails(self):
        lines=[item(3,f'nw-{n:02}') for n in range(3)]+[item(4,kind='pin')]
        # 9 stickers = $15; 4 pins = $14, one more sticker = $2 -> $31.
        self.assertEqual(quote(lines,self.catalog)['totalCents'],2900)
        with self.assertRaises(Problem):quote(lines+[item(1,'nw-04')],self.catalog)
        modified=copy.deepcopy(self.catalog);modified['pricing']['pin']['unitCents']=500
        modified['pricing']['pin']['bundles']=[]
        self.assertEqual(quote([item(3),item(5,kind='pin')],modified)['totalCents'],3000)

    def test_invalid_quantities(self):
        for quantity in [0,-1,1.5,True,'2',None,500,{},[]]:
            with self.subTest(quantity=quantity),self.assertRaises(Problem):quote([item(quantity)],self.catalog)

    def test_unknown_duplicate_and_unavailable_products(self):
        for lines in [[item(1,'nw-15')],[item(kind='shirt')],[item(),item()],[],None]:
            with self.subTest(lines=lines),self.assertRaises(Problem):quote(lines,self.catalog)
        self.catalog['variants'][0]['pin']=False
        with self.assertRaises(Problem):quote([item(kind='pin')],self.catalog)

    def test_client_price_is_ignored(self):
        line={**item(),'price':1,'totalCents':1}
        self.assertEqual(quote([line],self.catalog)['totalCents'],200)

    def test_prior_fulfillment_counts_toward_limits(self):
        with self.assertRaises(Problem):quote([item()],self.catalog,[item(3)])
        with self.assertRaises(Problem):quote([item(1,kind='pin')],self.catalog,[item(5,'nw-01','pin')])

    def test_email_allowlist_and_normalization(self):
        self.assertEqual(normalize_email(' Guest@EXAMPLE.TEST ', self.catalog), 'guest@example.test')
        for address in ['a@example.invalid', 'a@sub.example.test', 'a+b@example.test', 'bad', None, 'a'*250+'@example.test']:
            with self.subTest(address=address), self.assertRaises(Problem):
                normalize_email(address,self.catalog)

    def test_terms_fingerprint_changes_for_price_availability_and_pickup(self):
        baseline=version(self.catalog)
        for mutate in [lambda c:c['pricing']['pin'].update(unitCents=401),lambda c:c['variants'][0].update(pin=False),lambda c:c.update(pickupTerms='New date')]:
            c=copy.deepcopy(self.catalog);mutate(c);self.assertNotEqual(version(c),baseline)

    def test_only_supplied_community_channels_are_configured(self):
        community=load_community()
        self.assertEqual(community['instagram']['handle'],'')
        self.assertEqual(community['instagram']['url'],'')
        self.assertEqual(community['discord']['inviteUrl'],'')
        self.assertEqual(community['wechat']['qrImage'],'')

    def test_community_rejects_unsafe_urls_and_missing_qr(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory,'community.json')
            for config in [{'instagram':{'url':'javascript:alert(1)'}},{'discord':{'inviteUrl':'http://example.com'}},{'wechat':{'qrImage':'/assets/community/missing.png'}},{'wechat':{'qrImage':'/../secret.png'}}]:
                path.write_text(json.dumps(config))
                with self.assertRaises(ValueError):load_community(path)


class ServiceTests(unittest.TestCase):
    def make_service(self, *args, **kwargs):
        return Service(*args, **kwargs)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.now=1800000000
        self.mailer=MemoryMailer()
        self.s=self.make_service(load_catalog(),self.temp.name,self.mailer,clock=lambda:self.now,founder_hash=password_hash('test-only-strong-password'))
        self.user={'principal':'student@example.test','role':'customer','channel':'demo'}
        self.founder={'principal':'founder','role':'founder','channel':'local'}

    def tearDown(self):
        self.temp.cleanup()

    def body(self,items=None):
        return {'items':items or [item()],'version':version(self.s.catalog)}

    def create(self,items=None,key='test-key-001',user=None):
        return self.s.create(user or self.user,self.body(items),key)

    def change(self,order,action,user=None,**extra):
        return self.s.change(user or self.user,order['id'],{'action':action,'revision':order['revision'],**extra})

    def reconfirm(self,order):
        current=self.s.preview(order['quote']['items'],self.user)
        return self.change(order,'reconfirm',version=version(self.s.catalog),acceptedTotalCents=current['totalCents'])

    def set_drop(self,status,announcement='Local test announcement'):
        current=self.s.drop_status()
        return self.s.update_drop(self.founder,{'status':status,'announcement':announcement,'revision':current['revision']})

    def test_token_single_use_and_session_expiry(self):
        result=self.s.request_link('student@example.test','127.0.0.1','http://127.0.0.1:8000')
        self.assertNotIn('token',result)
        token=self.mailer.messages[-1][1]
        session=self.s.verify(token,'127.0.0.1')
        self.assertEqual(self.s.session(session,'customer')['principal'],self.user['principal'])
        with self.assertRaises(Problem):self.s.verify(token,'127.0.0.1')
        self.now+=86401
        with self.assertRaises(Problem):self.s.session(session)

    def test_expired_and_replaced_links_fail(self):
        self.s.request_link(self.user['principal'],'ip','http://localhost')
        first=self.mailer.messages[-1][1]
        self.s.request_link(self.user['principal'],'ip','http://localhost')
        second=self.mailer.messages[-1][1]
        with self.assertRaises(Problem):self.s.verify(first,'ip')
        self.now+=901
        with self.assertRaises(Problem):self.s.verify(second,'ip')

    def test_raw_tokens_not_stored(self):
        self.s.request_link(self.user['principal'],'ip','http://localhost')
        token=self.mailer.messages[-1][1]
        session=self.s.verify(token,'ip')
        self.assertNotIn(token.encode(),Path(self.temp.name,'naiwa.sqlite3').read_bytes())
        self.assertNotIn(session.encode(),Path(self.temp.name,'naiwa.sqlite3').read_bytes())

    def test_failed_delivery_invalidates_challenge(self):
        def fail(*args):raise RuntimeError('secret delivery failure')
        self.mailer.send=fail
        with self.assertRaises(Problem) as error:self.s.request_link(self.user['principal'],'ip','http://localhost')
        self.assertEqual(error.exception.status,503)
        self.assertNotIn('secret',str(error.exception))
        with self.s.store.transaction() as db:self.assertEqual(db.execute('SELECT count(*) AS count FROM challenges').fetchone()['count'],0)

    def test_email_rate_limit_is_persistent(self):
        for _ in range(3):self.s.request_link(self.user['principal'],'ip','http://localhost')
        other=self.make_service(self.s.catalog,self.temp.name,self.mailer,clock=lambda:self.now)
        with self.assertRaises(Problem) as error:other.request_link(self.user['principal'],'other-ip','http://localhost')
        self.assertEqual(error.exception.status,429)
        self.now+=901
        other.request_link(self.user['principal'],'other-ip','http://localhost')

    def test_verification_attempts_are_limited(self):
        for _ in range(20):
            with self.assertRaises(Problem):self.s.verify('invalid','ip')
        with self.assertRaises(Problem) as error:self.s.verify('invalid','ip')
        self.assertEqual(error.exception.status,429)

    def test_idempotent_retry_does_not_duplicate(self):
        first=self.create();second=self.create()
        self.assertEqual(first['id'],second['id'])
        self.assertEqual(len(self.s.list_orders(self.user)),1)
        with self.assertRaises(Problem):self.create([item(2)])

    def test_one_active_reservation_with_different_keys(self):
        self.create()
        with self.assertRaises(Problem) as error:self.create(key='another-key')
        self.assertEqual(error.exception.status,409)

    def test_concurrent_submissions_create_only_one(self):
        def submit(index):
            try:return self.create(key=f'parallel-{index}')['id']
            except Problem:return None
        with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(submit,range(6)))
        self.assertEqual(sum(r is not None for r in results),1)
        self.assertEqual(len(self.s.list_orders(self.user)),1)

    def test_concurrent_same_key_returns_same_order(self):
        with ThreadPoolExecutor(max_workers=5) as pool:results=list(pool.map(lambda _:self.create()['id'],range(5)))
        self.assertEqual(len(set(results)),1)

    def test_customer_cannot_read_or_mutate_other_customer(self):
        order=self.create()
        other={**self.user,'principal':'other@example.test'}
        self.assertEqual(self.s.list_orders(other),[])
        with self.assertRaises(Problem) as error:self.change(order,'cancel',other)
        self.assertEqual(error.exception.status,404)
        with self.assertRaises(Problem):self.s.dashboard(other)
        with self.assertRaises(Problem):self.s.export(other)

    def test_lifecycle_and_exact_payment(self):
        order=self.create([item(3)])
        with self.assertRaises(Problem):self.change(order,'confirm',self.founder)
        with self.assertRaises(Problem):self.change(order,'confirm')
        order=self.reconfirm(order)
        order=self.change(order,'confirm',self.founder)
        self.assertEqual(order['paid_cents'],0)
        self.set_drop('ready_for_pickup')
        for fields in [{'paidCents':500,'handoff':False},{'paidCents':499,'handoff':True},{'paidCents':'500','handoff':True}]:
            with self.assertRaises(Problem):self.change(order,'fulfill',self.founder,**fields)
        order=self.change(order,'fulfill',self.founder,paidCents=500,handoff=True)
        self.assertEqual((order['status'],order['paid_cents']),('fulfilled',500))
        with self.assertRaises(Problem):self.change(order,'fulfill',self.founder,paidCents=500,handoff=True)
        with self.assertRaises(Problem):self.change(order,'cancel')

    def test_edit_clears_reconfirmation_and_checks_revision(self):
        initial=self.create();order=self.reconfirm(initial)
        with self.assertRaises(Problem):self.change(initial,'edit',items=[item(2)],version=version(self.s.catalog))
        order=self.change(order,'edit',items=[item(2)],version=version(self.s.catalog))
        self.assertEqual(order['status'],'verified');self.assertIsNone(order['reconfirmed'])
        self.assertEqual(order['quote']['totalCents'],400)

    def test_edit_cannot_bypass_limits(self):
        order=self.create()
        with self.assertRaises(Problem):self.change(order,'edit',items=[item(500)],version=version(self.s.catalog))
        self.assertEqual(self.s.list_orders(self.user)[0]['quote']['totalCents'],200)

    def test_stale_price_requires_review_and_new_acceptance(self):
        order=self.reconfirm(self.create())
        self.s.catalog['pricing']['sticker']['unitCents']=250
        self.assertEqual(self.s.dashboard(self.founder)['reconfirmedCents'],0)
        with self.assertRaises(Problem):self.change(order,'confirm',self.founder)
        with self.assertRaises(Problem):self.change(order,'reconfirm',version=version(self.s.catalog),acceptedTotalCents=200)
        order=self.reconfirm(order)
        self.assertEqual(order['quote']['totalCents'],250)

    def test_stale_confirmed_cannot_be_fulfilled(self):
        order=self.change(self.reconfirm(self.create()),'confirm',self.founder)
        self.set_drop('ready_for_pickup')
        self.s.catalog['pickupTerms']='Different pickup terms'
        with self.assertRaises(Problem):self.change(order,'fulfill',self.founder,paidCents=200,handoff=True)
        order=self.change(order,'reopen',self.founder)
        self.assertEqual(order['status'],'verified')

    def test_customer_cannot_edit_confirmed_but_can_cancel(self):
        order=self.change(self.reconfirm(self.create()),'confirm',self.founder)
        with self.assertRaises(Problem):self.change(order,'edit',items=[item(2)],version=version(self.s.catalog))
        self.assertEqual(self.change(order,'cancel')['status'],'cancelled')

    def test_cancel_allows_new_order_but_old_retry_does_not_reopen(self):
        order=self.change(self.create(),'cancel')
        self.assertEqual(self.create()['status'],'cancelled')
        self.assertNotEqual(self.create(key='fresh-key-002')['id'],order['id'])

    def test_fulfilled_units_prevent_repeat_order_limit_bypass(self):
        order=self.change(self.reconfirm(self.create([item(3)])),'confirm',self.founder)
        self.set_drop('ready_for_pickup')
        self.change(order,'fulfill',self.founder,paidCents=500,handoff=True)
        self.set_drop('reservations_open')
        with self.assertRaises(Problem):self.create(key='new-after-fulfill')
        self.create([item(1,'nw-01')],key='other-variant')

    def test_legacy_deadline_does_not_release_active_slot(self):
        order = self.create()
        with self.s.store.transaction() as db:
            db.execute('UPDATE orders SET expires=? WHERE id=?', (self.now-1, order['id']))
        self.now += 365*86400
        self.assertEqual(self.s.list_orders(self.user), [order])
        with self.assertRaises(Problem):
            self.create(key='duplicate-order')
        self.change(order, 'cancel')
        self.assertEqual(self.s.dashboard(self.founder)['projectedCents'], 0)
        self.create(key='after-cancellation')

    def test_long_lived_order_can_be_collected_once(self):
        order = self.reconfirm(self.create([item(3)]))
        self.now += 365*86400
        order = self.change(order, 'confirm', self.founder)
        self.now += 365*86400
        self.s = self.make_service(load_catalog(), self.temp.name, self.mailer, clock=lambda:self.now)
        self.assertEqual(self.s.list_orders(self.user), [order])
        self.assertEqual(self.s.dashboard(self.founder)['reconfirmedCents'], 500)
        self.set_drop('ready_for_pickup')
        done = self.change(order, 'fulfill', self.founder, paidCents=500, handoff=True)
        self.assertEqual(done['status'], 'fulfilled')
        self.assertEqual(self.s.dashboard(self.founder)['reconfirmedCents'], 0)
        with self.assertRaises(Problem):
            self.change(done, 'fulfill', self.founder, paidCents=500, handoff=True)

    def test_demo_demand_excluded_from_real_gate_and_recommendations(self):
        self.reconfirm(self.create([item(3)]))
        dashboard=self.s.dashboard(self.founder)
        self.assertEqual(dashboard['reconfirmedCents'],500)
        self.assertEqual(dashboard['realReconfirmedCents'],0)
        row=next(d for d in dashboard['demand'] if d['variantId']=='nw-00' and d['type']=='sticker')
        self.assertEqual((row['verified'],row['demoRecommended'],row['recommended']),(3,3,0))

    def test_real_demand_and_flag_exclusion(self):
        self.user['channel']='external'
        order=self.reconfirm(self.create([item(3)]))
        self.assertEqual(self.s.dashboard(self.founder)['realReconfirmedCents'],500)
        self.change(order,'flag',self.founder)
        self.assertEqual(self.s.dashboard(self.founder)['projectedCents'],0)

    def test_dashboard_excludes_cancelled_and_fulfilled_demand(self):
        order=self.reconfirm(self.create())
        self.change(order,'cancel')
        dashboard=self.s.dashboard(self.founder)
        self.assertEqual(dashboard['projectedCents'],0)
        self.assertEqual(sum(d['recommended'] for d in dashboard['demand']),0)

    def test_csv_is_authenticated_and_does_not_repeat_order_totals(self):
        self.create([item(1),item(1,'nw-01')])
        output=self.s.export(self.founder)
        self.assertIn('order_total_cents',output)
        self.assertEqual(output.count(',400,'),1)
        self.assertIn('nw-01',output)

    def test_persistence_across_service_restart(self):
        order=self.create()
        other=self.make_service(self.s.catalog,self.temp.name,self.mailer,clock=lambda:self.now)
        self.assertEqual(other.list_orders(self.user)[0]['id'],order['id'])

    def test_founder_password_and_role_separation(self):
        self.assertFalse(password_matches('wrong',self.s.founder_hash))
        token=self.s.founder_login('test-only-strong-password','ip')
        self.assertEqual(self.s.session(token,'founder')['role'],'founder')
        with self.assertRaises(Problem):self.s.session(token,'customer')
        self.s.logout(token)
        with self.assertRaises(Problem):self.s.session(token)

    def test_drop_statuses_and_announcement_persist(self):
        self.assertEqual(list(DROP_STATUSES.values()),['Coming Soon','Reservations Open','Production Confirmed','In Production','Ready for Pickup','Sold Out','Drop Closed'])
        for status in DROP_STATUSES:
            self.assertEqual(self.set_drop(status,'奶蛙 news')['status'],status)
        other=self.make_service(self.s.catalog,self.temp.name,self.mailer,clock=lambda:self.now)
        self.assertEqual(other.drop_status()['announcement'],'奶蛙 news')
        self.assertEqual(other.drop_status()['status'],'drop_closed')

    def test_social_membership_is_not_a_reservation_condition(self):
        self.s.community={'instagram':{},'discord':{},'wechat':{}}
        self.assertEqual(self.create()['status'],'verified')

    def test_future_drop_cannot_mix_with_existing_history(self):
        other=copy.deepcopy(self.s.catalog)
        other['drop']['id']='drop-002'
        with self.assertRaises(ValueError):self.make_service(other,self.temp.name,self.mailer)

    def test_only_founder_can_change_drop_with_current_revision(self):
        body={'status':'coming_soon','announcement':'Hello','revision':self.s.drop_status()['revision']}
        with self.assertRaises(Problem) as error:self.s.update_drop(self.user,body)
        self.assertEqual(error.exception.status,403)
        self.s.update_drop(self.founder,body)
        with self.assertRaises(Problem):self.s.update_drop(self.founder,body)

    def test_invalid_drop_status_and_announcement_fail(self):
        for body in [{'status':'made-up','announcement':''},{'status':'coming_soon','announcement':'x'*1001},{'status':{},'announcement':'hello'}]:
            with self.assertRaises(Problem):self.s.update_drop(self.founder,{**body,'revision':1})

    def test_only_open_drop_accepts_new_reservations(self):
        for status in DROP_STATUSES:
            self.set_drop(status)
            if status=='reservations_open':
                self.change(self.create(key='open-drop-test'),'cancel')
            else:
                with self.assertRaises(Problem) as error:self.create(key='blocked-'+status)
                self.assertEqual(error.exception.status,409)

    def test_drop_closure_blocks_edits_but_cancellation_remains(self):
        order=self.create();self.set_drop('production_confirmed')
        with self.assertRaises(Problem):self.change(order,'edit',items=[item(2)],version=version(self.s.catalog))
        self.set_drop('drop_closed')
        with self.assertRaises(Problem):self.reconfirm(order)
        self.assertEqual(self.change(order,'cancel')['status'],'cancelled')

    def test_pickup_requires_ready_status_and_has_no_automatic_effect(self):
        order=self.change(self.reconfirm(self.create()),'confirm',self.founder)
        with self.assertRaises(Problem):self.change(order,'fulfill',self.founder,paidCents=200,handoff=True)
        self.set_drop('ready_for_pickup')
        self.assertEqual(self.s.list_orders(self.user)[0]['paid_cents'],0)
        order=self.change(order,'fulfill',self.founder,paidCents=200,handoff=True)
        self.assertEqual(order['status'],'fulfilled')


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.mailer=MemoryMailer()
        self.service=Service(load_catalog(),self.temp.name,self.mailer)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),lambda *args:None)
        self.port=self.server.server_port;self.origin=f'http://127.0.0.1:{self.port}'
        self.server.RequestHandlerClass=handler_for(self.service,self.origin)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()

    def request(self,path,method='GET',body=None,headers=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.port)
        h={'Origin':self.origin,'Content-Type':'application/json',**(headers or {})}
        connection.request(method,path,json.dumps(body) if body is not None else None,h)
        response=connection.getresponse();data=response.read();result=(response.status,dict(response.getheaders()),data)
        connection.close();return result

    def test_static_utf8_and_canonical_assets(self):
        status,headers,data=self.request('/')
        self.assertEqual(status,200);self.assertIn('奶蛙'.encode(),data)
        self.assertIn('Content-Security-Policy',headers)
        for n in range(15):
            status,headers,data=self.request(f'/assets/catalog/nw-{n:02}.svg')
            self.assertEqual(status,200);self.assertTrue(data.startswith(b'<svg'))

    def test_translation_resource_and_localized_http_errors(self):
        status,headers,raw=self.request('/locales.json')
        self.assertEqual(status,200)
        self.assertEqual(json.loads(raw)['Bag'],'购物袋')
        status,_,raw=self.request('/api/auth/request','POST',{'email':'bad'},{'Accept-Language':'zh-CN'})
        self.assertEqual(status,400)
        self.assertIn('主要邮箱地址',json.loads(raw)['error'])
        status,_,raw=self.request('/api/quote','POST',{'items':[item(4)]},{'Accept-Language':'zh'})
        self.assertEqual(status,400)
        self.assertIn('最多 3 张贴纸',json.loads(raw)['error'])
        status,_,raw=self.request('/api/auth/request','POST',{'email':'synthetic@example.test','language':'zh'})
        self.assertEqual(status,200)
        self.assertIn('未发送邮件',json.loads(raw)['message'])

    def test_private_files_and_path_traversal_not_served(self):
        for path in ['/../config/catalog.json','/%2e%2e/.local/naiwa.sqlite3','/.local/outbox/test.eml','/.git/config','/manage.py']:
            self.assertEqual(self.request(path)[0],404)

    def test_founder_and_customer_endpoints_require_auth(self):
        for path in ['/api/orders','/api/founder/dashboard','/api/founder/export']:
            self.assertEqual(self.request(path)[0],401)
        self.assertEqual(self.request('/api/orders','POST',{'items':[item()]})[0],401)
        self.assertEqual(self.request('/api/founder/drop','PATCH',{'status':'drop_closed','announcement':'','revision':1})[0],401)

    def test_public_drop_status_contains_no_customer_data(self):
        status,_,data=self.request('/api/drop')
        result=json.loads(data)
        self.assertEqual(status,200)
        self.assertEqual(set(result),{'id','status','announcement','announcementZh','revision','updated'})
        self.assertEqual(result['status'],'reservations_open')

    def test_cross_origin_and_bad_host_rejected(self):
        self.assertEqual(self.request('/api/auth/request','POST',{'email':'a@example.test'},{'Origin':'https://evil.test'})[0],403)
        self.assertEqual(self.request('/api/catalog',headers={'Host':'evil.test'})[0],403)
        self.assertEqual(self.request('/api/quote','POST',{'items':[item()]},{'Content-Type':'text/plain'})[0],415)

    def test_verification_cookie_and_authenticated_order(self):
        status,_,body=self.request('/api/auth/request','POST',{'email':'test@example.test'})
        self.assertEqual(status,200);self.assertNotIn(b'token',body)
        status,headers,_=self.request('/api/auth/verify','POST',{'token':self.mailer.messages[-1][1]})
        cookie=headers['Set-Cookie'];self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        auth={'Cookie':cookie.split(';')[0],'Idempotency-Key':'http-idempotency'}
        status,_,body=self.request('/api/orders','POST',{'items':[item()],'version':version(self.service.catalog)},auth)
        self.assertEqual(status,201);self.assertEqual(json.loads(body)['status'],'verified')
        self.assertEqual(self.request('/api/founder/dashboard',headers=auth)[0],403)


if __name__ == '__main__':
    unittest.main()
