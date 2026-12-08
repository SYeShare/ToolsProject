"""Offline maintenance; all user-facing operations acquire the service's instance lock."""
import os
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone, timedelta
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from .storage import Store, uid, now

SCHEMA=46
from .file_assets import records,check_files,asset_path,verify,publish,inventory,MAX_TOTAL,MAX_OBJECTS,require_space
from .file_backup import create_bundle,extract_bundle

def sidecars(path):
    return any(Path(str(path)+suffix).exists() for suffix in ("-wal","-shm","-journal"))

def check(db):
    if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
        raise RuntimeError("Database integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Database foreign key check failed")
    if db.execute("PRAGMA user_version").fetchone()[0]!=SCHEMA:
        raise RuntimeError("Backup schema does not match this release")
    records(db)
    if db.execute("SELECT 1 FROM privacy_audit a WHERE json_type(counts_json)<>'object' OR EXISTS(SELECT 1 FROM json_each(a.counts_json) WHERE key NOT IN ('memories','merges','outgoing_copies','events','relations','diaries','character_states','relation_events') OR type<>'integer' OR value<0) LIMIT 1").fetchone():
        raise RuntimeError("Invalid privacy audit counts")
    if db.execute("SELECT 1 FROM role_exchanges x JOIN runs r ON r.id=x.run_id JOIN conversations c ON c.id=x.conversation_id JOIN messages m ON m.id=r.trigger_message_id WHERE c.kind<>'group' OR r.conversation_id<>x.conversation_id OR m.conversation_id<>x.conversation_id OR m.sender_kind<>'user' OR r.max_turns NOT BETWEEN 2 AND 10 OR json_extract(x.request_json,'$.request_id')<>x.request_id OR json_extract(x.request_json,'$.turns')<>r.max_turns LIMIT 1").fetchone():
        raise RuntimeError("Invalid role exchange scope")
    if db.execute("SELECT 1 FROM companion_jobs x JOIN scheduled_jobs j ON j.id=x.job_id JOIN conversations c ON c.id=x.conversation_id LEFT JOIN life_events e ON e.id=x.event_id WHERE c.kind<>'private' OR j.conversation_id<>x.conversation_id OR j.owner_id<>c.owner_id OR j.generation<>'text' OR j.frequency<>'once' OR j.include_memory<>0 OR j.include_relation<>0 OR j.turns<>1 OR j.cooldown_minutes<120 OR (e.id IS NOT NULL AND e.conversation_id<>x.conversation_id) LIMIT 1").fetchone():
        raise RuntimeError("Invalid companion task scope")
    if db.execute("SELECT 1 FROM character_states s JOIN conversations c ON c.id=s.conversation_id JOIN characters r ON r.id=s.character_id WHERE c.owner_id<>r.owner_id LIMIT 1").fetchone():
        raise RuntimeError("Invalid character state scope")
    if db.execute("SELECT 1 FROM relation_events e JOIN conversations c ON c.id=e.conversation_id JOIN characters r ON r.id=e.character_id LEFT JOIN relations x ON x.id=e.relation_id WHERE c.owner_id<>r.owner_id OR (x.id IS NOT NULL AND (x.conversation_id<>e.conversation_id OR x.character_id<>e.character_id OR x.member_epoch<>e.member_epoch OR x.target<>e.target OR x.target_epoch<>e.target_epoch)) LIMIT 1").fetchone():
        raise RuntimeError("Invalid relation event scope")
    if db.execute("SELECT 1 FROM memory_merges q LEFT JOIN memories s ON s.id=q.source_id LEFT JOIN memories t ON t.id=q.replacement_id JOIN conversations c ON c.id=q.conversation_id WHERE c.kind<>'private' OR (s.id IS NOT NULL AND (s.conversation_id<>q.conversation_id OR s.status<>'rejected')) OR (t.id IS NOT NULL AND t.conversation_id<>q.conversation_id) LIMIT 1").fetchone():
        raise RuntimeError("Invalid memory merge lineage")
    if db.execute("SELECT 1 FROM memory_shares sh JOIN memories t ON t.id=sh.target_id JOIN conversations a ON a.id=sh.source_conversation_id JOIN conversations b ON b.id=sh.target_conversation_id LEFT JOIN memory_metadata x ON x.memory_id=t.id LEFT JOIN memories s ON s.id=sh.source_id WHERE a.kind<>'private' OR b.kind<>'private' OR a.owner_id<>b.owner_id OR t.conversation_id<>b.id OR t.owner_id<>b.owner_id OR x.memory_id IS NULL OR x.valid_until IS NULL OR (s.id IS NOT NULL AND s.conversation_id<>a.id) LIMIT 1").fetchone():
        raise RuntimeError("Invalid memory share lineage")
    if db.execute("SELECT 1 FROM life_events e JOIN conversations c ON c.id=e.conversation_id LEFT JOIN messages m ON m.id=e.source_message_id WHERE e.owner_id<>c.owner_id OR (e.source_message_id IS NOT NULL AND (m.conversation_id<>e.conversation_id OR m.seq<>e.anchor_seq OR m.sender_kind<>'user' OR m.status<>'committed')) LIMIT 1").fetchone():
        raise RuntimeError("Invalid life event source")
    if db.execute("SELECT 1 FROM character_versions v LEFT JOIN character_versions p ON p.id=v.parent_id WHERE (v.version_no=1 AND v.parent_id IS NOT NULL) OR (v.version_no>1 AND (p.id IS NULL OR p.character_id<>v.character_id OR p.version_no<>v.version_no-1)) LIMIT 1").fetchone():
        raise RuntimeError("Invalid persona version chain")
    for table,column,fields in (("character_versions","snapshot_json",{"name","persona","style","background","boundaries"}),("character_growth_proposals","patch_json",{"style","background"})):
        for (raw,) in db.execute("SELECT "+column+" FROM "+table):
            value=json.loads(raw)
            if not isinstance(value,dict) or not value or not set(value)<=fields or (table=="character_versions" and set(value)!=fields) or any(not isinstance(v,str) or len(v)>12000 for v in value.values()):
                raise RuntimeError("Invalid persona snapshot")
    if db.execute("SELECT 1 FROM channel_draft_redactions x JOIN outbox o ON o.id=x.outbox_id LEFT JOIN bilibili_submissions s ON s.outbox_id=o.id LEFT JOIN bilibili_article_params p ON p.outbox_id=o.id WHERE o.title<>'' OR o.content<>'' OR o.resolution_note IS NOT NULL OR o.approved_until IS NOT NULL OR o.status NOT IN ('rejected','sent','failed','confirmed_sent','confirmed_failed','manual_done') OR (s.outbox_id IS NOT NULL AND (s.state NOT IN ('published','rejected') OR s.note<>'[已脱敏]')) OR (p.outbox_id IS NOT NULL AND (p.summary<>? OR p.tags<>'')) LIMIT 1",("■"*200,)).fetchone():
        raise RuntimeError("Invalid redacted draft")
    if db.execute("SELECT 1 FROM channel_redactions x JOIN inbound_events e ON e.id=x.event_id WHERE e.content<>'' OR e.actor_id<>'' OR EXISTS(SELECT 1 FROM outbox o WHERE o.source_id=e.id AND NOT EXISTS(SELECT 1 FROM channel_draft_redactions d WHERE d.outbox_id=o.id)) LIMIT 1").fetchone():
        raise RuntimeError("Invalid channel redaction reference")
    if db.execute("SELECT 1 FROM channel_schedule_occurrences h JOIN channel_schedules j ON j.id=h.job_id JOIN outbox o ON o.id=h.outbox_id WHERE o.channel_id<>j.channel_id OR o.source_id IS NOT NULL LIMIT 1").fetchone():
        raise RuntimeError("Invalid channel schedule reference")
    if db.execute("SELECT 1 FROM channel_model_policy p JOIN channel_accounts a ON a.id=p.account_id WHERE a.mode NOT IN ('mock','manual') LIMIT 1").fetchone() or db.execute("SELECT 1 FROM channel_model_attempts g JOIN channels c ON c.id=g.channel_id JOIN channel_accounts a ON a.id=g.account_id JOIN characters r ON r.id=g.character_id JOIN model_profiles m ON m.id=g.model_id LEFT JOIN outbox o ON o.id=g.id WHERE a.owner_id<>c.owner_id OR r.owner_id<>c.owner_id OR m.owner_id<>c.owner_id OR (g.state='completed' AND (o.id IS NULL OR o.channel_id<>g.channel_id OR o.account_id<>a.external_account_id OR o.platform<>a.platform OR o.mode<>a.mode)) OR (g.state<>'completed' AND o.id IS NOT NULL) LIMIT 1").fetchone():
        raise RuntimeError("Invalid channel model attempt reference")
    if db.execute("SELECT 1 FROM channel_draft_generations g JOIN outbox o ON o.id=g.outbox_id JOIN channels c ON c.id=o.channel_id JOIN channel_accounts a ON a.id=g.account_id JOIN characters r ON r.id=g.character_id JOIN model_profiles m ON m.id=g.model_id WHERE a.owner_id<>c.owner_id OR r.owner_id<>c.owner_id OR m.owner_id<>c.owner_id OR a.platform<>o.platform OR a.mode<>o.mode OR a.external_account_id<>o.account_id LIMIT 1").fetchone():
        raise RuntimeError("Invalid channel draft generation reference")
    if db.execute("SELECT 1 FROM bilibili_article_params p JOIN outbox o ON o.id=p.outbox_id WHERE o.platform<>'bilibili' OR o.mode<>'manual' LIMIT 1").fetchone() or db.execute("SELECT 1 FROM bilibili_submissions s JOIN outbox o ON o.id=s.outbox_id JOIN channel_accounts a ON a.id=s.account_id WHERE o.status<>'manual_done' OR a.platform<>'bilibili' OR a.mode<>'manual' OR a.external_account_id<>o.account_id OR s.approved_digest<>o.approved_digest LIMIT 1").fetchone():
        raise RuntimeError("Invalid Bilibili article submission reference")
    if db.execute("SELECT 1 FROM x_sandbox_policy p JOIN channel_accounts a ON a.id=p.account_id WHERE a.platform<>'x' OR a.mode<>'mock' LIMIT 1").fetchone() or db.execute("SELECT 1 FROM x_sandbox_attempts l JOIN channel_accounts a ON a.id=l.account_id JOIN channels c ON c.id=l.channel_id WHERE a.platform<>'x' OR a.mode<>'mock' OR a.owner_id<>c.owner_id LIMIT 1").fetchone():
        raise RuntimeError("Invalid X sandbox policy or attempt owner")
    if db.execute("""SELECT 1 FROM qq_sandbox_events q JOIN inbound_events e ON e.id=q.inbound_id JOIN channels c ON c.id=e.channel_id JOIN channel_accounts a ON a.id=q.account_id WHERE e.source<>'qq_sandbox' OR a.owner_id<>c.owner_id OR a.platform<>'qq' OR a.mode<>'mock' LIMIT 1""").fetchone() or db.execute("SELECT 1 FROM inbound_events e LEFT JOIN qq_sandbox_events q ON q.inbound_id=e.id WHERE e.source='qq_sandbox' AND q.inbound_id IS NULL LIMIT 1").fetchone():
        raise RuntimeError("Invalid QQ sandbox event reference")
    if db.execute("""SELECT 1 FROM channels c LEFT JOIN channel_accounts a ON a.owner_id=c.owner_id AND a.platform=c.platform AND a.mode=c.mode AND a.external_account_id=c.account_id WHERE a.id IS NULL LIMIT 1""").fetchone():
        raise RuntimeError("Missing channel account policy")
    if db.execute("""SELECT 1 FROM channel_role_bindings b JOIN channels c ON c.id=b.channel_id JOIN characters r ON r.id=b.character_id WHERE c.owner_id<>r.owner_id LIMIT 1""").fetchone():
        raise RuntimeError("Invalid channel role binding")
    if db.execute("""SELECT 1 FROM channel_account_calls l JOIN channel_accounts a ON a.id=l.account_id JOIN channels c ON c.id=l.channel_id WHERE a.owner_id<>c.owner_id LIMIT 1""").fetchone():
        raise RuntimeError("Invalid channel usage owner")
    if db.execute("SELECT id FROM owners WHERE id='local'").fetchone() is None:
        raise RuntimeError("Not a CyberLife database")
    from .voice_engine import validate_clip, MAX_TOTAL_BYTES
    if db.execute("SELECT COALESCE(SUM(bytes),0) FROM tts_audio").fetchone()[0]>MAX_TOTAL_BYTES:
        raise RuntimeError("Audio storage exceeds limit")
    for data, size, ms, digest, state in db.execute("SELECT a.data,a.bytes,a.duration_ms,a.sha256,j.state FROM tts_audio a JOIN tts_requests j ON j.id=a.job_id"):
        try:
            meta=validate_clip(data)
            if (meta["bytes"],meta["duration_ms"],meta["sha256"],state)!=(size,ms,digest,"completed"):
                raise ValueError("Audio metadata mismatch")
        except (ValueError,TypeError) as exc:
            raise RuntimeError("Invalid saved audio") from exc

    if db.execute("""SELECT 1 FROM message_assets x JOIN image_resources a ON a.id=x.asset_id JOIN messages m ON m.id=x.message_id JOIN conversations c ON c.id=m.conversation_id WHERE a.owner_id<>c.owner_id OR a.scope<>'library' OR m.sender_kind<>'user' OR c.kind<>'private' LIMIT 1""").fetchone():
        raise RuntimeError("Invalid message attachment reference")
    from .image_assets import decode_png, MAX_TOTAL
    from .image_generation import MAX_PREVIEWS, MAX_PREVIEW_BYTES
    count,total=db.execute("SELECT COUNT(*),COALESCE(SUM(length(preview_png)),0) FROM image_generation_jobs WHERE preview_png IS NOT NULL").fetchone()
    if count>MAX_PREVIEWS or total>MAX_PREVIEW_BYTES:
        raise RuntimeError("Generation preview storage exceeds limit")
    for data,size,digest in db.execute("SELECT preview_png,size,sha256 FROM image_generation_jobs WHERE preview_png IS NOT NULL"):
        try:
            if hashlib.sha256(data).hexdigest()!=digest or decode_png(data)[:2]!=(size,size):raise ValueError("Preview metadata mismatch")
        except (ValueError,TypeError) as exc:raise RuntimeError("Invalid generation preview") from exc
    if db.execute("""SELECT 1 FROM image_generation_jobs j JOIN image_resources a ON a.id=j.asset_id WHERE j.owner_id<>a.owner_id OR a.scope<>'library' OR a.sha256<>j.sha256 OR a.width<>j.size OR a.height<>j.size LIMIT 1""").fetchone():
        raise RuntimeError("Invalid generated image reference")
    if db.execute("""SELECT 1 FROM role_avatars r JOIN image_resources a ON a.id=r.asset_id JOIN characters c ON c.id=r.character_id
        WHERE c.owner_id<>a.owner_id OR (a.scope='role' AND a.scope_id<>r.character_id) LIMIT 1""").fetchone():
        raise RuntimeError("Invalid role avatar reference")
    if db.execute("""SELECT 1 FROM message_avatars r JOIN image_resources a ON a.id=r.asset_id JOIN messages m ON m.id=r.message_id
        JOIN conversations c ON c.id=m.conversation_id WHERE c.owner_id<>a.owner_id OR m.sender_kind<>'character'
        OR m.status<>'committed' OR (a.scope='role' AND a.scope_id<>m.character_id) LIMIT 1""").fetchone():
        raise RuntimeError("Invalid message avatar reference")
    if db.execute("SELECT COALESCE(SUM(bytes),0) FROM image_resources").fetchone()[0]>MAX_TOTAL:
        raise RuntimeError("Image storage exceeds limit")
    for data,thumb,w,h,side,digest,tdigest,size in db.execute("SELECT data,thumbnail,width,height,thumb_side,sha256,thumbnail_sha256,bytes FROM image_resources"):
        try:
            if len(data)+len(thumb)!=size or hashlib.sha256(data).hexdigest()!=digest or hashlib.sha256(thumb).hexdigest()!=tdigest or decode_png(data)[:2]!=(w,h) or decode_png(thumb)[:2]!=(side,side):
                raise ValueError("Avatar metadata mismatch")
        except (ValueError,TypeError) as exc:
            raise RuntimeError("Invalid saved image") from exc

def copy_db(source, target):
    # SQLite online backup, not a raw file copy; publish only after integrity checks.
    if target.exists():
        raise FileExistsError(target)
    db_size=source.execute("PRAGMA page_count").fetchone()[0]*source.execute("PRAGMA page_size").fetchone()[0]
    require_space(target.parent,db_size)
    temp=target.with_name(target.name+"."+uid()+".tmp")
    try:
        with closing(sqlite3.connect(temp)) as dst:
            source.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            check(dst)
        os.rename(temp,target)
    finally:
        temp.unlink(missing_ok=True)
    return target

def daily_backup(db,root):
    folder=root/"backups"
    folder.mkdir(parents=True,exist_ok=True)
    check_files(db.conn,root)
    if records(db.conn):
        target=folder/("daily-v"+str(SCHEMA)+"-"+datetime.now(timezone.utc).strftime("%Y-%m-%d")+".zip")
        if not target.exists():create_bundle(db.conn,root,target,copy_db)
        return target
    target=folder/("daily-"+datetime.now(timezone.utc).strftime("%Y-%m-%d")+".sqlite3")
    if target.exists():
        with closing(sqlite3.connect(target.as_uri()+"?mode=ro&immutable=1",uri=True)) as prior:
            if prior.execute("PRAGMA user_version").fetchone()[0]!=SCHEMA:
                target=folder/("daily-v"+str(SCHEMA)+"-"+datetime.now(timezone.utc).strftime("%Y-%m-%d")+".sqlite3")
    if not target.exists():
        copy_db(db.conn,target)
    return target

def backup_inventory(root,when=None):
    """Read-only retention report. No backup is ever removed by this function."""
    folder=root/"backups"
    when=when or datetime.now(timezone.utc)
    daily=[];manual=[];protected=[];other=[]
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise RuntimeError("Invalid backup directory")
    if folder.exists():
        for path in folder.iterdir():
            if path.is_symlink() or not path.is_file() or getattr(path.lstat(),"st_file_attributes",0)&1024:
                continue
            name=path.name
            row={"name":name,"bytes":path.stat().st_size}
            match=re.fullmatch(r"daily-(?:v\d+-)?(\d{4}-\d{2}-\d{2})\.(sqlite3|zip)",name)
            if match:
                try:
                    day=datetime.strptime(match[1],"%Y-%m-%d").date()
                    daily.append((day,row))
                    continue
                except ValueError:
                    pass
            if re.fullmatch(r"manual-\d{8}-\d{6}-[0-9a-f-]{36}\.(sqlite3|zip)",name):
                manual.append(row)
            elif name.startswith(("schema-v","before-restore-")):
                protected.append(row)
            else:
                other.append(row)
    manual.sort(key=lambda row:row["name"],reverse=True)
    cutoff=when.astimezone(timezone.utc).date()-timedelta(days=6)
    candidates=[row for day,row in daily if day<cutoff]+manual[3:]
    all_rows=[row for day,row in daily]+manual+protected+other
    return {"count":len(all_rows),"bytes":sum(row["bytes"] for row in all_rows),
            "protected_count":len(protected),"unknown_count":len(other),
            "candidate_count":len(candidates),"candidate_bytes":sum(row["bytes"] for row in candidates),
            "daily_days":7,"manual_keep":3,"automatic_delete":False}

def backup_database(root,prefix="manual"):
    path=root/"data"/"cyberlife.sqlite3"
    if not path.is_file():
        raise RuntimeError("No existing CyberLife database")
    folder=root/"backups"
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(prefix+"-"+datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")+"-"+uid()+".sqlite3")
    # The caller holds the instance lock. A cleanly stopped WAL database can be
    # opened immutable without creating WAL/SHM sidecars. Never ignore an existing WAL.
    options="?mode=ro" if sidecars(path) else "?mode=ro&immutable=1"
    with closing(sqlite3.connect(path.as_uri()+options,uri=True)) as src:
        check_files(src,root)
        if records(src):return create_bundle(src,root,target.with_suffix(".zip"),copy_db)
        return copy_db(src,target)

def restore_database(root,source):
    # Caller holds the same instance lock as the server. Refuse uncheckpointed files.
    source=source.resolve(strict=True)
    path=root/"data"/"cyberlife.sqlite3"
    if source==path.resolve() or not source.is_file() or sidecars(source) or sidecars(path):
        raise RuntimeError("Stop CyberLife cleanly; use a standalone backup file")
    path.parent.mkdir(parents=True,exist_ok=True)
    # Staged extraction, database copy, and WAL/checkpoint working space.
    require_space(path.parent,3*source.stat().st_size)
    with TemporaryDirectory(prefix="restore-",dir=path.parent) as name:
        stage=Path(name)
        staged=stage/"cyberlife.sqlite3"
        imported=[]
        bundle=stage/"bundle"
        if source.suffix.lower()==".zip":
            snapshot,imported=extract_bundle(source,bundle,check)
            with closing(sqlite3.connect(snapshot.as_uri()+"?mode=ro&immutable=1",uri=True)) as src:
                copy_db(src,staged)
        else:
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as src:
                check(src)
                if records(src):raise RuntimeError("File assets require a portable ZIP backup")
                copy_db(src,staged)
        db=Store(stage)
        try:
            db.recover()
            # A restored database must not replay old external authorizations.
            with db.tx():
                db.execute("UPDATE scheduler_state SET paused=1 WHERE id=1")
                db.execute("UPDATE media_profiles SET enabled=0,revision=revision+1 WHERE archived_at IS NULL")
                db.execute("UPDATE media_settings SET revision=revision+1 WHERE id=1")
                db.execute("UPDATE stt_settings SET enabled=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE tts_settings SET enabled=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE audio_policy SET auto_cleanup=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE vision_capabilities SET enabled=0,revision=revision+1")
                db.execute("UPDATE image_generation_settings SET enabled=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE image_generation_live SET enabled=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE image_generation_comfy SET enabled=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE info_network SET mode='direct',proxy='',daily_native_limit=0,fetch_enabled=0,revision=revision+1 WHERE id=1")
                db.execute("UPDATE info_policies SET mode='off',guard=NULL,expires_at=NULL,revision=revision+1")
                db.execute("UPDATE model_profiles SET enabled=0,revision=revision+1 WHERE base_url LIKE 'http://%' OR base_url LIKE 'https://10.%' OR base_url LIKE 'https://172.%' OR base_url LIKE 'https://192.168.%'")
                db.execute("UPDATE lan_settings SET urls_json='[]',revision=revision+1")
                db.execute("UPDATE scheduled_jobs SET enabled=0,next_due_at=NULL,approval_json=NULL,revision=revision+1")
                db.execute("UPDATE companion_policies SET enabled=0,issued_at=NULL,expires_at=NULL,guard_json=NULL,revision=revision+1 WHERE enabled=1")
                db.execute("UPDATE channels SET enabled=0,revision=revision+1,updated_at=?",(now(),))
                db.execute("UPDATE channel_accounts SET enabled=0,revision=revision+1")
                db.execute("UPDATE channel_draft_policy SET enabled=0,revision=revision+1")
                db.execute("UPDATE channel_model_policy SET enabled=0,revision=revision+1")
                db.execute("UPDATE channel_schedules SET enabled=0,next_due_at=NULL,expires_at=NULL,guard_digest=NULL,revision=revision+1")
                db.execute("UPDATE channel_retention SET enabled=0,expires_at=NULL,revision=revision+1")
                db.execute("UPDATE character_growth_proposals SET status='stale',revision=revision+1 WHERE status='pending'")
                db.execute("UPDATE memories SET status='rejected',revision=revision+1,updated_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE status='approved' AND id IN (SELECT target_id FROM memory_shares)")
                db.execute("UPDATE character_states SET enabled=0,locked=0,expires_at=NULL,revision=revision+1 WHERE enabled=1 OR locked=1")
                db.execute("UPDATE relation_events SET status='stale',revision=revision+1 WHERE status='pending'")
                db.execute("UPDATE channel_model_attempts SET state='unknown' WHERE state='reserved'")
                db.execute("UPDATE x_sandbox_policy SET enabled=0,revision=revision+1")
                db.execute("UPDATE x_sandbox_attempts SET state='unknown' WHERE state='reserved'")
                db.execute("UPDATE conversation_memory_policies SET mode='confirm',grant_json=NULL,revision=revision+1,updated_at=? WHERE mode='auto'",(now(),))
                db.execute("UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE status='approved'",(now(),))
        finally:
            db.close()
        with closing(sqlite3.connect(staged)) as dst:
            dst.execute("PRAGMA journal_mode=DELETE")
            check(dst)
        prior=backup_database(root,"before-restore") if path.exists() else None
        if sidecars(path):
            raise RuntimeError("Database sidecars remain; restore refused")
        count,total=inventory(root)
        missing=[]
        for aid,size,digest in imported:
            final=asset_path(root,aid)
            if final.exists() or final.is_symlink():verify(final,size,digest)
            else:missing.append((aid,size,digest))
        if count+len(missing)>MAX_OBJECTS or total+sum(n for _,n,_ in missing)>MAX_TOTAL:
            raise RuntimeError("Insufficient file asset capacity for safe restore; old files retained")
        if missing:require_space(root,sum(n for _,n,_ in missing))
        for aid,size,digest in missing:
            publish(root,aid,bundle/"file-assets"/(aid+".bin"),size,digest)
        # Immutable existing files are never removed. Database switch is last.
        with closing(sqlite3.connect(staged.as_uri()+"?mode=ro&immutable=1",uri=True)) as dst:
            check_files(dst,root)
        os.replace(staged,path)
        return prior

def maintenance(cfg,backup=False,restore=None,confirmed=False):
    from .main import instance_lock
    from .lifecycle import port_available
    if not port_available(cfg.port):
        print("Stop CyberLife first; no process will be killed.")
        return 1
    try:
        with instance_lock(cfg.data_dir):
            if backup:
                print("Database backup:",backup_database(cfg.data_dir))
            elif restore:
                if not confirmed:
                    raise RuntimeError("Restore requires --confirm-restore")
                prior=restore_database(cfg.data_dir,Path(restore))
                print("Restored. Previous database backup:",prior or "none")
                print("Global pause enabled; scheduled jobs/channels disabled; auto memory grants revoked.")
        return 0
    except (OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print("Maintenance failed:",type(exc).__name__,str(exc))
        return 1
