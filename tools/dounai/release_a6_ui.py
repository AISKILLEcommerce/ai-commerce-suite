"""Desktop operations for the independent Alpha 6 release registry."""
import argparse
import csv
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from zoneinfo import ZoneInfo

from browser_resources import shared_quota
from flow_result import record
from release5 import ALPHA6_LEDGER, LEDGER, ledger, pack
from release_a6 import edit, initialize, status
from release_a6_catalog import by_kind, stage_profiles
from release_external import asset_overlay, batch, rows, update_metadata
from release_flow import change_state, export_batch, reschedule
from release_protocol import PLATFORMS, assess
from release_worker import service_command
from release_watch import configure as watch_configure, set_enabled as watch_enabled, view as watch_view


class Desktop:
    def __init__(self, root, registry):
        self.root = root
        self.registry = registry
        self.tables = {}
        root.title('豆奶 V5.0 Alpha 6 · 发布工作台')
        root.geometry('1210x730')
        header = ttk.Frame(root, padding=14)
        header.pack(fill='x')
        self.summary = tk.StringVar()
        ttk.Label(header, textvariable=self.summary, wraplength=1120).pack(anchor='w')
        self.book = ttk.Notebook(root)
        self.book.pack(expand=True, fill='both', padx=14, pady=(0, 14))
        self.page('素材', ('名称', 'SKU', '状态', 'SHA-256'), (
            ('选择视频', self.import_videos), ('导入文件夹', self.folder),
            ('添加后台监控', self.configure_watch),
            ('CSV / Excel', self.import_sheet), ('批量绑定 SKU', self.bind_sku),
            ('编辑文案', self.caption), ('登记质检和使用权', self.admit)))
        self.page('目录监控', ('目录', '启用', '间隔（秒）', '最近扫描', '最近错误'), (
            ('添加或修改监控', self.configure_watch), ('启用监控', lambda: self.toggle_watch(True)),
            ('暂停监控', lambda: self.toggle_watch(False)), ('查看导入状态', self.watch_records),
            ('刷新', self.refresh)))
        self.page('发布账号', ('主体', '用户名', '类型', '启用', '每日上限', '档案'), (
            ('导入比特档案', self.import_profiles), ('导入账号资料', lambda: self.import_json('accounts')), ('编辑账号', self.account),
            ('启用账号', lambda: self.toggle(True)), ('暂停账号', lambda: self.toggle(False))))
        self.page('商品权限', ('商品 ID', '本地 SKU', '变体', '账号', '价格', '库存', '权限', '核对时间'), (
            ('批量导入', lambda: self.import_json('listings')), ('编辑商品权限', self.listing)))
        self.page('发布计划', ('任务', 'SKU', '德国时间', '账号', '状态'), (
            ('从选中素材生成排期', self.plan), ('批量改期', self.move), ('批量授权', self.approve),
            ('暂停选中', lambda: self.change('paused')), ('恢复选中', lambda: self.change('planned')),
            ('取消未提交', lambda: self.change('cancelled')), ('导出人工包', self.export),
            ('回填人工结果', self.receipt)))
        self.page('自动发布', ('事件', '任务', '时间', '回执'), (
            ('启动服务', self.start), ('暂停领取', lambda: self.control('pause')),
            ('恢复领取', self.start), ('停止服务', lambda: self.control('stop')),
            ('紧急停止', self.emergency), ('刷新', self.refresh), ('查看回执', self.event_details)))
        self.page('接口与资源', ('项目', '状态或阻断原因'), (
            ('刷新', self.refresh), ('配置接口资料', self.adapter_config), ('查看完整状态', self.resource_details)))
        self.refresh()
        self.root.after(3000, self.tick)

    def page(self, name, columns, actions):
        frame = ttk.Frame(self.book, padding=10)
        self.book.add(frame, text=name)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x', pady=(0, 10))
        for title, callback in actions:
            ttk.Button(buttons, text=title, command=lambda call=callback: self.action(call)).pack(side='left', padx=3)
        table = ttk.Treeview(frame, columns=columns, show='headings', selectmode='extended')
        scroller = ttk.Scrollbar(frame, command=table.yview)
        scroller.pack(side='right', fill='y')
        table.configure(yscrollcommand=scroller.set)
        for column in columns:
            table.heading(column, text=column)
            table.column(column, width=130, minwidth=70)
        table.pack(fill='both', expand=True)
        self.tables[name] = table

    def action(self, callback):
        try:
            callback()
            self.refresh()
        except (ValueError, RuntimeError, OSError, KeyError, sqlite3.Error) as error:
            messagebox.showerror('操作失败', str(error), parent=self.root)

    def selected(self, page):
        selection = self.tables[page].selection()
        if not selection:
            raise ValueError('请先选择记录')
        return selection

    def form(self, title, initial):
        if initial and all(isinstance(value,(str,bool,int)) for value in initial.values()):
            return self.fields(title, initial)
        window = tk.Toplevel(self.root)
        window.title(title)
        window.geometry('700x520')
        window.transient(self.root)
        window.grab_set()
        field = tk.Text(window, wrap='word', padx=9, pady=9)
        field.insert('1.0', json.dumps(initial, indent=2, ensure_ascii=False))
        field.pack(expand=True, fill='both', padx=9, pady=9)
        result = []
        def save():
            try:
                result.append(json.loads(field.get('1.0', 'end')))
            except ValueError as error:
                messagebox.showerror('填写格式有误', str(error), parent=window)
                return
            window.destroy()
        ttk.Button(window, text='确认', command=save).pack(pady=(0, 9))
        window.wait_window()
        return result[0] if result else None

    def fields(self, title, initial):
        labels = dict(subject='平台主体', binding='浏览器档案', username='账号用户名', zone='时区',
                      market='市场', language='语言', type='账号类型', group='分组', limit='每日上限',
                      start='允许发布起始分钟', end='允许发布截止分钟', gap='最短间隔（分钟）',
                      enabled='启用', verified='身份已核实', post_permission='有发布权限',
                      identity_evidence='主体和权限证据', id='平台商品 ID', sku='本地 SKU', variant='平台变体 SKU',
                      asset_version='商品资产版本', store='店铺', currency='币种', price='变体价格',
                      stock='变体库存', permission='商品权限', source='挂载入口', status='商品状态',
                      name='商品名称', evidence='证据', checked_at='最后核对时间（含时区）',
                      account_type='目标账号类型', description='德语发布描述', origin='素材来源',
                      product_quality='商品质检结果', quality_evidence='商品质检证据',
                      unpublished_evidence='未发布确认', rights_evidence='使用权依据',
                      ai='AI 生成声明', commercial='商业披露', product_required='需要挂载商品')
        window = tk.Toplevel(self.root)
        window.title(title)
        window.transient(self.root)
        window.grab_set()
        fields = ttk.Frame(window, padding=12)
        fields.pack(fill='both',expand=True)
        fields.columnconfigure(1, weight=1)
        values = {}
        options = {'type': ('白号','橱窗','待核对','暂停','异常'),'account_type': ('白号','橱窗'),
                   'product_quality': ('','pass','fail'),'permission': ('unknown','allowed','denied')}
        for row, (key, value) in enumerate(initial.items()):
            ttk.Label(fields, text=labels.get(key,key)).grid(row=row,column=0,sticky='w',padx=(0,10),pady=2)
            variable = tk.BooleanVar(value=value) if type(value) is bool else tk.StringVar(value=value)
            values[key] = variable
            if type(value) is bool:
                input_widget = ttk.Checkbutton(fields,variable=variable)
            elif key in options:
                input_widget = ttk.Combobox(fields,textvariable=variable,values=options[key],state='readonly')
            else:
                input_widget = ttk.Entry(fields,textvariable=variable,width=52)
            input_widget.grid(row=row,column=1,sticky='ew',pady=2)
        result = []
        def save():
            try:
                result.append({key:int(variable.get()) if type(initial[key]) is int else variable.get()
                               for key,variable in values.items()})
            except ValueError:
                messagebox.showerror('填写格式有误','计数及间隔必须是整数',parent=window)
                return
            window.destroy()
        ttk.Button(window,text='确认',command=save).pack(pady=(0,10))
        window.wait_window()
        return result[0] if result else None

    def show(self, title, data):
        view = tk.Toplevel(self.root)
        view.title(title)
        view.geometry('790x500')
        field = tk.Text(view, padx=10, pady=10, wrap='word')
        field.insert('1.0', json.dumps(data, ensure_ascii=False, indent=2))
        field.configure(state='disabled')
        field.pack(fill='both', expand=True)

    def metadata(self):
        return self.fields('导入商品与来源', {'sku':'', 'asset_version':'', 'origin':'',
                           'account_type':'白号', 'market':'DE', 'description':''})

    def import_videos(self):
        files = filedialog.askopenfilenames(filetypes=[('MP4', '*.mp4')])
        if files:
            meta = self.metadata()
            if meta:
                self.show('导入结果', batch(self.registry, [dict(meta, path=path) for path in files]))

    def import_sheet(self):
        path = filedialog.askopenfilename(filetypes=[('素材清单','*.csv *.xlsx')])
        if path:
            self.show('导入结果', batch(self.registry, rows(path)))

    def folder(self):
        path = filedialog.askdirectory()
        if path:
            metadata = self.metadata()
            if metadata:
                entries = [dict(metadata,path=str(item)) for item in Path(path).glob('*.mp4')]
                self.show('扫描导入结果',batch(self.registry,entries))

    def configure_watch(self):
        selection = self.tables['目录监控'].selection()
        directory = selection[0] if selection else filedialog.askdirectory()
        if directory:
            initial = next((item['config'] for item in self.watch['directories'] if item['root']==directory),
                           dict(interval=30,stable=20,manifest=None,metadata={},enabled=True))
            config = self.form('后台目录及 CSV／Excel 清单配置',initial)
            if config:
                watch_configure(self.registry,directory,**config)

    def toggle_watch(self, enabled):
        for directory in self.selected('目录监控'):
            watch_enabled(self.registry,directory,enabled)

    def watch_records(self):
        self.show('后台导入状态',self.watch['files'])

    def bind_sku(self):
        ids = self.selected('素材')
        first = self.media[ids[0]]
        record = self.fields('给选中素材绑定 SKU 与商品版本',
                             dict(sku=first['sku'], asset_version=first['asset_version']))
        if record:
            update_metadata(self.registry, ids, record)

    def caption(self):
        ids = self.selected('素材')
        first = self.media[ids[0]]
        record = self.form('填写德语文案和话题', dict(description=first.get('description',''),
                                                   hashtags=first.get('hashtags', [])))
        if record:
            update_metadata(self.registry, ids, record)

    def admit(self):
        for sha in self.selected('素材'):
            entry = self.media[sha]
            proof = self.form('填写已取得的质检、历史和权利证据', dict(sku=entry['sku'],
                asset_version=entry['asset_version'], product_quality='', quality_evidence='',
                unpublished_evidence='', rights_evidence='', ai=True, commercial=False,
                product_required=entry.get('account_type') == '橱窗'))
            if proof is not None:
                edit(self.registry, 'admit', dict(sha256=sha, proof=proof))

    def import_json(self, name):
        path = filedialog.askopenfilename(filetypes=[('JSON','*.json')])
        if path:
            edit(self.registry, name, json.loads(Path(path).read_text(encoding='utf-8-sig')))

    def import_profiles(self):
        chosen = filedialog.askopenfilename(filetypes=[('档案清单','*.csv *.json')])
        if not chosen:
            return
        path = Path(chosen)
        if path.suffix.lower() == '.csv':
            with path.open(encoding='utf-8-sig',newline='') as stream:
                records = list(csv.DictReader(stream))
        else:
            records = json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(records, dict):
                records = records.get('list') or (records.get('data') or {}).get('list', [])
        with ledger(self.registry,True) as db:
            count = stage_profiles(db, records)
        self.show('档案导入', {'新增待核对':count})

    def account(self):
        selection = self.tables['发布账号'].selection()
        data = self.accounts[selection[0]] if selection else dict(subject='', binding='', username='',
            zone='Europe/Berlin', market='DE', language='de-DE', type='待核对', group='', limit=5,
            start=540, end=1200, gap=60, enabled=False, verified=False, post_permission=False, identity_evidence='')
        changed = self.form('账号资料与权限证据', data)
        if changed is not None:
            edit(self.registry, 'accounts', [changed])

    def toggle(self, enabled):
        edit(self.registry, 'accounts', [dict(self.accounts[key], enabled=enabled)
                                         for key in self.selected('发布账号')])

    def listing(self):
        selection = self.tables['商品权限'].selection()
        data = self.listings[selection[0]] if selection else dict(subject='', id='', sku='', variant='',
            asset_version='', store='', market='DE', currency='EUR', price='', stock=0, permission='unknown',
            source='Mein Shop', status='active', name='', evidence='', checked_at='')
        changed = self.form('商品映射与权限证据', data)
        if changed is not None:
            edit(self.registry, 'listings', [changed])

    def plan(self):
        selection = self.selected('素材')
        initial = dict(start=datetime.now(ZoneInfo('Europe/Berlin')).date().isoformat(), days=7,
                       minutes=[600, 660, 720, 780, 840], candidates=[])
        for sha in selection:
            entry = self.media[sha]
            proof = entry.get('proof') or {}
            candidate = dict(sha256=sha, description=entry.get('description',''), hashtags=entry.get('hashtags', []),
                settings=dict(method='schedule', visibility='private', comments=True, hd=True,
                              ai=proof.get('ai'), commercial=proof.get('commercial')),
                listing_keys={})
            for key, item in self.listings.items():
                if item['sku'] == entry['sku'] and item['asset_version'] == entry['asset_version']:
                    if sum(1 for value in self.listings.values() if value['subject']==item['subject']
                           and value['sku']==item['sku'] and value['asset_version']==item['asset_version'])==1:
                        candidate['listing_keys'][item['subject']] = key
            initial['candidates'].append(candidate)
        data = self.form('德国时间排期、文案与发布设置', initial)
        if data:
            self.show('排期结果', edit(self.registry, 'plan', data))

    def move(self):
        ids = self.selected('发布计划')
        changes = self.form('输入带时区的 ISO 时间，改期后需重新授权',
                            {key:self.plans[key]['when'] for key in ids})
        if changes:
            if not set(changes).issubset(ids):
                raise ValueError('只能改期选中的任务')
            with ledger(self.registry, True) as db:
                reschedule(db, changes)

    def approve(self):
        ids = self.selected('发布计划')
        tasks = [self.plans[key] for key in ids]
        adapters = {task['adapter'] for task in tasks}
        if len(adapters)!=1:
            raise ValueError('每份授权仅能包含同一种适配器')
        adapter = adapters.pop()
        execution = 'offline' if self.mode=='synthetic' else 'assisted' if adapter=='manual' else adapter
        scope = dict(limit=len(ids), expires=(datetime.now(ZoneInfo('Europe/Berlin'))+timedelta(hours=1)).isoformat(),
                     adapter=adapter, execution=execution,
                     subjects=sorted({task['subject'] for task in tasks}), skus=sorted({task['sku'] for task in tasks}),
                     methods=sorted({task['settings']['method'] for task in tasks}),
                     visibility=sorted({task['settings']['visibility'] for task in tasks}))
        if adapter!='manual':
            scope.update(platform_evidence='', user_evidence='', disclosures_confirmed=False,
                         hashes={task['plan']:task['sha256'] for task in tasks})
        proposal = self.form('确认选中计划的授权范围', dict(ids=list(ids), scope=scope))
        if proposal:
            self.show('授权凭证', edit(self.registry, 'approve', proposal))

    def change(self, state):
        selected = self.selected('发布计划')
        if state == 'cancelled' and not messagebox.askyesno('取消排期', '取消选中的未提交任务？'):
            return
        with ledger(self.registry, True) as db:
            for key in selected:
                change_state(db, key, state)

    def export(self):
        path = filedialog.askdirectory()
        if not path:
            return
        data = self.form('人工发布包授权', dict(approval='', ids=list(self.selected('发布计划'))))
        if data:
            self.show('人工交接', str(export_batch(data['approval'], data['ids'], self.registry, path, assisted=True)))

    def receipt(self):
        initial = dict(plan=self.selected('发布计划')[0], proof={})
        data = self.form('实际作品或预约凭证', initial)
        if data:
            record(data['plan'], data['proof'], self.registry, assisted=True)

    def start(self):
        service_command(self.registry, 'enable')
        pulse = json.loads(status(self.registry)['controls'].get('a6_heartbeat', '{}'))
        if pulse.get('state') == 'running' and time.time()-pulse.get('time', 0) < 5:
            return
        script = Path(__file__).with_name('release_a6.py')
        log = self.registry.with_suffix('.service.log')
        with log.open('ab') as output:
            subprocess.Popen([sys.executable, str(script), '--db', str(self.registry), 'serve'],
                             cwd=script.parent, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                             stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def control(self, command):
        service_command(self.registry, command)

    def emergency(self):
        if messagebox.askyesno('紧急停止', '停止领取新任务并保留已提交任务的占用？'):
            self.control('emergency')

    def fill(self, page, rows):
        table = self.tables[page]
        prior = set(table.selection())
        table.delete(*table.get_children())
        for key, values in rows:
            table.insert('', 'end', iid=key, values=values)
            if key in prior:
                table.selection_add(key)

    def event_details(self):
        self.show('执行日志与凭证', [self.events[int(key)] for key in self.selected('自动发布')])

    def adapter_config(self):
        selection = self.selected('接口与资源')
        platform = next((key for key, value in PLATFORMS.items() if value.name == selection[0]), None)
        if platform not in ('direct_post','shop','web'):
            raise ValueError('请选择官方普通发布、Shop 或网页接口')
        with ledger(self.registry) as db:
            row = db.execute("SELECT value FROM control WHERE name=?", ('adapter_'+platform,)).fetchone()
        values = self.form('接口资料登记，敏感凭据不在此保存', json.loads(row[0]) if row else
                           dict(app_id='', market='DE', authorization_evidence='', scopes=[]))
        if values is None:
            return
        if set(values) != {'app_id','market','authorization_evidence','scopes'} or (
                not all(isinstance(values[k], str) for k in ('app_id','market','authorization_evidence')) or
                not isinstance(values['scopes'], list) or not all(isinstance(value,str) for value in values['scopes'])):
            raise ValueError('应用、市场、权限证据和作用域字段不完整')
        with ledger(self.registry, True) as db:
            db.execute("INSERT OR REPLACE INTO control VALUES (?,?)", ('adapter_'+platform,pack(values)))

    def resource_details(self):
        self.show('接口状态与资源', self.resources)

    def refresh(self):
        details = status(self.registry)
        self.mode = details['controls'].get('flow_mode')
        self.watch = watch_view(self.registry)
        pulse = json.loads(details['controls'].get('a6_heartbeat', '{}'))
        online = pulse.get('state') == 'running' and time.time()-pulse.get('time', 0) < 6
        modes = {'synthetic':'隔离模拟', 'protocol_fixture':'协议夹具', 'assisted':'正式发布台账'}
        labels = {'planned':'待执行','paused':'暂停','submitting':'提交中','unknown':'结果未知',
                  'cancelled':'已取消','handed_off':'人工交接',
                  'scheduled':'模拟预约' if self.mode=='synthetic' else '已预约',
                  'published':'模拟发布' if self.mode=='synthetic' else '已登记发布',
                  'prechecking':'平台预检中','processing':'平台处理中','failed':'平台已确认失败'}
        counts = '   '.join(f'{labels.get(k,k)} {v}' for k,v in details['state'].items())
        with ledger(self.registry) as db:
            configured = dict(db.execute("SELECT name,value FROM control WHERE name LIKE 'adapter_%'"))
            has_catalog = db.execute("SELECT 1 FROM sqlite_master WHERE name='a6_catalog'").fetchone()
            self.accounts = by_kind(db,'account') if has_catalog else {}
            self.listings = by_kind(db,'listing') if has_catalog else {}
            self.plans = {r['id']: dict(json.loads(r['body']), state=r['state']) for r in
                          db.execute('SELECT * FROM flow_plan ORDER BY day,slot,id')}
            self.media = {}
            for r in db.execute("""SELECT m.hash,s.path,s.sku,s.evidence,r.proof FROM media m
                    JOIN source s USING(hash) LEFT JOIN flow_ready r USING(hash) WHERE m.class='new'
                    AND NOT EXISTS(SELECT 1 FROM claims WHERE claims.hash=m.hash)"""):
                origin = json.loads(r['evidence'])
                if origin.get('external'):
                    origin.update(asset_overlay(db,r['hash']))
                    self.media[r['hash']] = dict(origin, proof=json.loads(r['proof']) if r['proof'] else None)
        metrics = details['metrics']
        self.summary.set(f'{modes.get(self.mode,"本地查看")}   后台{"在线" if online else "离线"}   '
                         f'未占用新素材 {len(self.media)}   今日计划 {metrics['today']}   '
                         f'执行账号 {len(metrics['active'])}   导入阻断 {metrics['blocked_imports']}   '
                         f'执行阻断 {metrics['failures']}   {counts}')
        self.fill('素材', [(sha,(r['name'],r['sku'],'待排期' if r['proof'] else '待质检',sha))
                           for sha,r in self.media.items()])
        self.fill('目录监控',[(r['root'],(r['root'],r['config']['enabled'],r['config']['interval'],
                          datetime.fromtimestamp(r['last_scan']).isoformat(timespec='seconds') if r['last_scan'] else '',
                          r['error'] or '')) for r in self.watch['directories']])
        self.fill('发布账号', [(k,(k,r['username'],r['type'],r['enabled'],r.get('limit',5),r['binding']))
                               for k,r in self.accounts.items()])
        self.fill('商品权限', [(k,tuple(r.get(f) for f in ('id','sku','variant','subject','price','stock',
                                                         'permission','checked_at'))) for k,r in self.listings.items()])
        self.fill('发布计划', [(k,(k,r['sku'], datetime.fromisoformat(r['when']).astimezone(
                                 ZoneInfo('Europe/Berlin')).isoformat(timespec='minutes'),
                                 r['subject'],labels.get(r['state'],r['state']))) for k,r in self.plans.items()])
        self.events = {r['id']:r for r in details['events']}
        self.fill('自动发布', [(str(k),(r['action'],r['key'],r['stamp'],r['details'])) for k,r in self.events.items()])
        self.resources = {value.name: assess(key, 'immediate') or ['可用方式：'+', '.join(value.stages)]
                          for key,value in PLATFORMS.items()}
        self.resources['发布计数（按证据类型）'] = details['result_totals']
        self.resources['Shop 网关配置'] = ('已提供配置，平台主体与授权由执行时核验' if details['gateway_configured']
                                             else '缺少获准签名网关配置与运行凭据')
        for key, value in PLATFORMS.items():
            if 'adapter_'+key in configured:
                self.resources[value.name] = dict(status=self.resources[value.name],
                                                 configured=json.loads(configured['adapter_'+key]))
        if self.mode != 'synthetic':
            try:
                self.resources['比特浏览器'] = shared_quota().status()
            except (ValueError, OSError, sqlite3.Error) as error:
                self.resources['比特浏览器'] = str(error)
        self.fill('接口与资源', [(k,(k, json.dumps(v, ensure_ascii=False))) for k,v in self.resources.items()])

    def tick(self):
        try:
            self.refresh()
        except (ValueError, OSError, sqlite3.Error) as error:
            self.summary.set(str(error))
        self.root.after(3000, self.tick)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', type=Path, default=ALPHA6_LEDGER)
    args = parser.parse_args()
    if args.db.resolve() == LEDGER.resolve():
        parser.error('请选择 Alpha 6 独立台账')
    root = tk.Tk()
    if not args.db.is_file():
        if not messagebox.askyesno('初始化发布工作台', '从 Alpha 5.2 防重台账创建 Alpha 6 发布台账？'):
            root.destroy()
            return
        initialize(args.db.resolve(), offline=False)
    Desktop(root, args.db)
    root.mainloop()


if __name__ == '__main__':
    main()
