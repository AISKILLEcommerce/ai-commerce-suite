"""Persistent dispatch scope. Remote monitoring is independent of this gate."""


def current(con):
    row=con.execute('SELECT id,batch,at FROM dispatch_scopes ORDER BY id DESC LIMIT 1').fetchone()
    return dict(row) if row else None


def allows(con, row, epoch, require_scope):
    from lifecycle_v43 import copy_block,superseded
    if superseded(con,row['id']) or copy_block(con,row['id']):return False
    scope=current(con)
    if scope is None:
        return epoch is None and not require_scope
    if scope['id']!=epoch:
        return False
    if scope['batch'].startswith('v43-copy-pilot:') and row['id']!=scope['batch'].partition(':')[2]:
        return False
    return con.execute('''SELECT 1 FROM dispatch_scope_members m
        JOIN free_drafts d ON d.task_id=m.task_id AND d.version=m.version
        WHERE m.scope_id=? AND m.task_id=? AND d.authorized_version=d.version''',(epoch,row['id'])).fetchone() is not None
