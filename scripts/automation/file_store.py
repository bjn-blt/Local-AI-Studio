"""User-chosen storage, streamed uploads and persistent per-artifact capabilities.

Never exposes an arbitrary-path read/write endpoint. Only the native chooser can
grant a destination, and only accepted uploads/job results become readable files.
Model working files stay separate from the user's canonical saved results.
"""
import contextlib
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from input_storage import engine_directory

from platform_runtime import ROOT
TOKEN=re.compile(r'^[a-f0-9]{32}$')
PICKER_LOCK=threading.Lock()
VERIFIED={}
VERIFIED_LOCK=threading.Lock()
IMAGES={'.png','.jpg','.jpeg','.webp'}
RESULT_EXTENSIONS=IMAGES|{'.mp4','.wav','.flac','.glb','.obj','.srt','.txt','.json'}
RESULT_LABELS={'Summary','Decision','Concept refinements','Image','Video','Music','Audio','3D Model','Text','Subtitles','Settings','Result','Landscape Video','Portrait Video','Resume Data','Story Plan','English Translation','Answer','Transcript','Search Results'}
KINDS={'pipeline':'Complete Video','text':'Text And Vision','image':'Image','video':'Video',
       'decision':'Structured decision','ncm':'NCM summary',
       'music':'Music','tts':'Speech','asr':'Transcription','3d':'3D Object',
       'upscale':'Image Upscaling','mesh_cleanup':'Mesh Cleanup','search':'Semantic Search','recolor':'Image Recolor'}
READABLE_RESULT_KINDS=frozenset(('text','asr','search','decision','ncm'))


def file_policy(kind):
    """File-producing tasks have an optional destination and a fixed default."""
    return {'save_required':False,'save_supported':kind in KINDS and kind not in READABLE_RESULT_KINDS,
            'readable_result':kind in READABLE_RESULT_KINDS,'default_location':str(ROOT/'outputs')}


class RetryInputsUnavailable(ValueError):
    def __init__(self,missing_inputs=(),*,save_folder_required=False):
        super().__init__('Some original files are unavailable. Reattach them before trying again.' if missing_inputs else
                         'The original save folder is unavailable. Choose a save folder before trying again.')
        self.missing_inputs=list(missing_inputs);self.save_folder_required=save_folder_required


def upload_extensions(kind,slot):
    if slot in ('image','mask') and kind in ('text','image','video','3d','upscale','recolor'):return IMAGES
    return {('asr','input'):{'.wav','.mp3','.flac','.m4a','.ogg','.mp4','.webm'},
            ('mesh_cleanup','input'):{'.glb'},('search','index'):{'.json'},('pipeline','resume'):{'.json'}}.get((kind,slot),set())


def choose_folder():
    if not PICKER_LOCK.acquire(blocking=False):raise ValueError('A Save Folder Dialog Is Already Open')
    try:
        from native_dialogs import choose_folder as native_choose_folder
        return native_choose_folder(ROOT)
    finally:PICKER_LOCK.release()


def sha256(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2),b''):digest.update(block)
    return digest.hexdigest()


class FileStore:
    def __init__(self,root=ROOT):
        self.root=Path(root);self.state=self.root/'state/queue/files.sqlite3'
        self.upload_lock=threading.RLock()

    @contextlib.contextmanager
    def database(self):
        self.state.parent.mkdir(parents=True,exist_ok=True)
        con=sqlite3.connect(self.state,timeout=10);con.row_factory=sqlite3.Row
        try:
            con.execute('CREATE TABLE IF NOT EXISTS destinations (id TEXT PRIMARY KEY,path TEXT,kind TEXT,created REAL,job_id TEXT)')
            con.execute('CREATE TABLE IF NOT EXISTS uploads (id TEXT PRIMARY KEY,destination TEXT,kind TEXT,slot TEXT,path TEXT,bytes INTEGER,sha256 TEXT)')
            con.execute('CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY,job_id TEXT,path TEXT,fallback TEXT,bytes INTEGER,sha256 TEXT,label TEXT)')
            con.execute('CREATE TABLE IF NOT EXISTS settings (job_id TEXT PRIMARY KEY,value TEXT)')
            con.execute('CREATE TABLE IF NOT EXISTS upload_sessions (id TEXT PRIMARY KEY,kind TEXT,created REAL,job_id TEXT)')
            con.execute('CREATE TABLE IF NOT EXISTS retry_sources (upload_id TEXT PRIMARY KEY,original_upload TEXT)')
            yield con;con.commit()
        finally:con.close()

    def record(self,table,identifier):
        if table not in ('destinations','uploads','artifacts','upload_sessions') or not isinstance(identifier,str) or not TOKEN.fullmatch(identifier):raise ValueError('Invalid File Selection')
        with self.database() as con:row=con.execute('SELECT * FROM '+table+' WHERE id=?',(identifier,)).fetchone()
        if not row:raise ValueError('File Selection Not Found. Please Choose Again.')
        return dict(row)

    def create_destination(self,folder,kind):
        if kind not in KINDS:raise ValueError('Unsupported Task')
        parent=Path(folder).resolve(strict=True)
        if not parent.is_dir() or str(parent).startswith('\\\\'):raise ValueError('Choose A Local Folder')
        # Keep application/model/system folders out of the native save workflow.
        protected=[self.root/name for name in ('apps','environments','models','scripts','state','logs','configs')]
        protected += [Path(os.environ[name]) for name in ('SystemRoot','ProgramFiles','ProgramW6432') if os.environ.get(name)]
        if any(parent.is_relative_to(path.resolve()) for path in protected):raise ValueError('Choose A Personal Folder Outside Application Or System Files')
        self.check_space(parent)
        base=f'{KINDS[kind]} - '+datetime.datetime.now().strftime('%Y-%m-%d %H-%M-%S')
        for suffix in range(1000):
            path=parent/(base+(f' ({suffix+1})' if suffix else ''))
            try:path.mkdir();break
            except FileExistsError:continue
        else:raise ValueError('Choose Another Save Folder')
        identifier=uuid.uuid4().hex
        with self.database() as con:con.execute('INSERT INTO destinations VALUES (?,?,?,?,NULL)',(identifier,str(path),kind,time.time()))
        return {'id':identifier,'label':path.name,'location':str(path)}

    def default_destination(self,kind):
        """Grant only Studio's fixed outputs folder; never a caller-supplied path."""
        if not file_policy(kind)['save_supported']:raise ValueError('This task does not need an output folder')
        parent=self.root/'outputs'
        if parent.resolve()!=self.root.resolve()/'outputs':raise ValueError('The default output folder changed')
        parent.mkdir(exist_ok=True)
        return self.create_destination(parent,kind)

    def selected_directory(self,selected):
        directory=Path(selected['path'])
        if directory.resolve()!=directory.absolute() or not directory.is_dir():
            raise ValueError('The selected folder changed or is unavailable')
        return directory

    def check_space(self,path,needed=0):
        if shutil.disk_usage(str(self.root)).free-needed<75*1024**3:raise ValueError('Keep At Least 75 GiB Free On The Studio Drive')
        if shutil.disk_usage(str(path)).free-needed<512*1024**2:raise ValueError('The Selected Drive Needs More Free Space')

    def prepare_uploads(self,kind):
        if kind not in READABLE_RESULT_KINDS:raise ValueError('This task requires a save folder')
        self.check_space(self.root)
        identifier=uuid.uuid4().hex
        with self.database() as con:con.execute('INSERT INTO upload_sessions VALUES (?,?,?,NULL)',(identifier,kind,time.time()))
        return {'id':identifier}

    def private_directory(self,identifier):
        if not isinstance(identifier,str) or not TOKEN.fullmatch(identifier):raise ValueError('Invalid upload session')
        cache=(self.root/'cache').resolve();base=self.root/'cache/private-uploads';directory=base/identifier
        # Never follow a replaced temporary directory/junction into personal files.
        if cache!=self.root.resolve()/'cache' or base.resolve()!=cache/'private-uploads' or directory.resolve()!=base.resolve()/identifier:
            raise ValueError('Temporary upload folder changed')
        return directory

    def selection(self,identifier,kind):
        # Destination IDs and private session IDs are both opaque capabilities.
        try:selected=self.record('destinations',identifier);private=False
        except ValueError:selected=self.record('upload_sessions',identifier);private=True
        if selected['job_id'] or selected['kind']!=kind:raise ValueError('Choose a new file session for this task')
        if time.time()-selected['created']>86400:raise ValueError('File selection expired. Choose it again.')
        return selected,private

    def receive(self,destination,kind,slot,name,length,stream):
        with self.upload_lock:return self._receive(destination,kind,slot,name,length,stream)

    def _receive(self,destination,kind,slot,name,length,stream):
        selected,private=self.selection(destination,kind)
        extension=Path(name).suffix.lower()
        if extension not in upload_extensions(kind,slot):raise ValueError('Unsupported File Type For This Field')
        limit=32*1024**2 if extension in IMAGES else (16*1024**2 if extension=='.json' else 512*1024**2)
        if not 0<length<=limit:raise ValueError(f'Choose A File Smaller Than {limit//1024**2} MiB')
        directory=self.private_directory(destination) if private else self.selected_directory(selected)/'Inputs'
        if not private and directory.resolve()!=directory.absolute():raise ValueError('Save folder changed')
        directory.mkdir(parents=private,exist_ok=True)
        if not private and not directory.resolve().is_relative_to(Path(selected['path']).resolve()):raise ValueError('Save Folder Changed')
        self.check_space(directory,length)
        identifier=uuid.uuid4().hex
        # Keep recognizable names, but never trust browser names as paths.
        stem=re.sub(r'[^\w .-]','',Path(name.replace('\\','/')).stem,flags=re.UNICODE).strip(' .')[:70] or 'Input'
        if stem.upper().split('.')[0] in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(10)],*[f'LPT{i}' for i in range(10)]}:stem='Input'
        digest=hashlib.sha256();remaining=length
        for number in range(1000):
            path=directory/(stem+(f' {number+1}' if number else '')+extension)
            try:target=path.open('xb');break
            except FileExistsError:continue
        else:raise ValueError('Too Many Uploads With This Name. Choose A New Folder.')
        try:
            with target:
                while remaining:
                    block=stream.read(min(1024**2,remaining))
                    if not block:raise ValueError('Upload Was Interrupted. Choose The File Again.')
                    target.write(block);digest.update(block);remaining-=len(block)
            if extension=='.json':json.loads(path.read_text(encoding='utf-8-sig'))
            if extension in IMAGES:
                from platform_runtime import worker_python
                inspection=subprocess.run([str(worker_python('recolor',ROOT)),str(ROOT/'scripts/automation/inspect-upload.py'),str(path)],
                    capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                if inspection.returncode:raise ValueError('Choose A Valid PNG, JPEG Or WebP Image Under 40 Megapixels')
            if extension=='.glb':
                with path.open('rb') as source:
                    if source.read(4)!=b'glTF':raise ValueError('Choose A Binary GLB Model')
            with self.database() as con:con.execute('INSERT INTO uploads VALUES (?,?,?,?,?,?,?)',(identifier,destination,kind,slot,str(path),length,digest.hexdigest()))
        except BaseException:
            with contextlib.suppress(OSError):path.unlink(missing_ok=True)
            raise
        return {'token':'upload:'+identifier,'bytes':length,'extension':extension,'label':slot.replace('_',' ').title()+' Attached'}

    def uploaded(self,token):
        if not isinstance(token,str) or not token.startswith('upload:'):raise ValueError('Choose An Uploaded File')
        item=self.record('uploads',token[7:]);path=Path(item['path'])
        if not path.is_file() or path.stat().st_size!=item['bytes'] or sha256(path)!=item['sha256']:raise ValueError('The Uploaded File Changed. Upload It Again.')
        return item

    def validate_inputs(self,kind,payload,destination):
        for slot,value in payload.items():
            if isinstance(value,str) and value.startswith('upload:'):
                item=self.uploaded(value)
                if item['destination']!=destination or item['kind']!=kind or item['slot']!=slot:raise ValueError('This Attachment Belongs To Another Task Or Field')

    def bind(self,destination,job_id,settings):
        selected=self.record('destinations',destination)
        if selected['job_id']:raise ValueError('This Save Folder Is Already Assigned To A Task')
        settings={**settings,'save_folder':selected['path']}
        with self.database() as con:
            changed=con.execute('UPDATE destinations SET job_id=? WHERE id=? AND job_id IS NULL',(job_id,destination)).rowcount
            if changed!=1:raise ValueError('This Save Folder Is Already Assigned')
            con.execute('INSERT INTO settings VALUES (?,?) ON CONFLICT(job_id) DO UPDATE SET value=excluded.value',(job_id,json.dumps(settings,ensure_ascii=False)))

    def bind_uploads(self,identifier,kind,job_id,payload,settings):
        with self.upload_lock:
            selected=self.record('upload_sessions',identifier)
            if kind not in READABLE_RESULT_KINDS or selected['kind']!=kind or selected['job_id']:
                raise ValueError('This upload session belongs to another task')
            if time.time()-selected['created']>86400:raise ValueError('File selection expired. Choose it again.')
            self.validate_inputs(kind,payload,identifier)
            with self.database() as con:
                changed=con.execute('UPDATE upload_sessions SET job_id=? WHERE id=? AND job_id IS NULL',(job_id,identifier)).rowcount
                if changed!=1:raise ValueError('This upload session is already assigned')
                # An input session grants no output folder or export permission.
                con.execute('INSERT INTO settings VALUES (?,?)',(job_id,json.dumps(settings,ensure_ascii=False)))

    def release_uploads(self,identifier):
        with self.upload_lock:
            selected=self.record('upload_sessions',identifier)
            if selected['job_id']:raise ValueError('A queued task owns these attachments')
            if not self.clean_private_uploads(identifier):raise ValueError('A changed temporary file was retained for safety')
            with self.database() as con:
                con.execute('DELETE FROM uploads WHERE destination=?',(identifier,))
                con.execute('DELETE FROM upload_sessions WHERE id=? AND job_id IS NULL',(identifier,))
        return {'released':True}

    def clean_private_uploads(self,identifier):
        """Delete only registered, unchanged temporary files; never recurse."""
        directory=self.private_directory(identifier);complete=True
        with self.database() as con:items=[dict(row) for row in con.execute('SELECT * FROM uploads WHERE destination=?',(identifier,))]
        for item in items:
            self.clean_working_copy(item)
            path=Path(item['path'])
            if path.parent!=directory or path.is_symlink() or path.resolve().parent!=directory.resolve():
                complete=False;continue
            if path.exists():
                if path.is_file() and path.stat().st_size==item['bytes'] and sha256(path)==item['sha256']:path.unlink()
                else:complete=False
        with contextlib.suppress(OSError):directory.rmdir()
        return complete

    def settings(self,job_id):
        if not self.state.exists():return None
        with self.database() as con:row=con.execute('SELECT value FROM settings WHERE job_id=?',(job_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def capture(self,job_id,settings):
        with self.database() as con:con.execute('INSERT INTO settings VALUES (?,?)',(job_id,json.dumps(settings,ensure_ascii=False)))

    def retry_source(self,item):
        """Recover only the registered bytes, never a similarly named file."""
        current=item;seen=set()
        for _ in range(32):
            if current['id'] in seen:break
            seen.add(current['id']);source=Path(current['path'])
            paths=[source]+list(self.working_paths(current))
            for path in paths:
                try:
                    if path.is_symlink() or path.resolve()!=path.absolute():continue
                    if path.is_file() and path.stat().st_size==item['bytes'] and sha256(path)==item['sha256']:return path
                except OSError:continue
            with self.database() as con:
                row=con.execute('SELECT original_upload FROM retry_sources WHERE upload_id=?',(current['id'],)).fetchone()
            if not row:break
            current=self.record('uploads',row[0])
            if any(current[key]!=item[key] for key in ('kind','slot','bytes','sha256')):break
        raise FileNotFoundError('The original attachment is unavailable')

    def retry_plan(self,job_id,kind,payload,settings,file_slots):
        """Validate a retry without creating any grants, files or job records."""
        sources={};missing=[]
        for slot in file_slots:
            token=payload.get(slot)
            if not token:continue
            try:
                # Legacy path-only inputs contain no original content hash. Ask
                # for reattachment instead of silently using possibly new bytes.
                if not isinstance(token,str) or not token.startswith('upload:'):raise ValueError('No original file hash')
                item=self.record('uploads',token[7:])
                try:owner=self.record('destinations',item['destination'])
                except ValueError:owner=self.record('upload_sessions',item['destination'])
                if owner['job_id']!=job_id or item['kind']!=kind or item['slot']!=slot:raise ValueError('Attachment ownership changed')
                sources[slot]={'item':item,'path':self.retry_source(item)}
            except (OSError,ValueError):missing.append(slot)
        with self.database() as con:
            row=con.execute('SELECT * FROM destinations WHERE job_id=? AND kind=? ORDER BY created DESC LIMIT 1',(job_id,kind)).fetchone()
        destination=dict(row) if row else None;folder_missing=False
        if destination:
            try:
                folder=Path(destination['path'])
                if not folder.is_dir() or folder.resolve()!=folder.absolute():raise ValueError('The granted folder changed')
                self.check_space(folder)
            except (OSError,ValueError):folder_missing=True
        elif settings.get('save_folder'):folder_missing=True
        if missing or folder_missing:raise RetryInputsUnavailable(missing,save_folder_required=folder_missing)
        self.check_space(self.root,sum(value['item']['bytes'] for value in sources.values()))
        return {'kind':kind,'input':payload,'settings':settings,'sources':sources,'destination':destination,'retried_from':job_id}

    @contextlib.contextmanager
    def retry_copy(self,plan,job_id):
        """Prepare fresh retry capabilities, rolling back only newly owned data."""
        payload=json.loads(json.dumps(plan['input'],ensure_ascii=False))
        settings=json.loads(json.dumps(plan['settings'],ensure_ascii=False))
        settings['retried_from']=plan['retried_from']
        destination=uuid.uuid4().hex if plan['destination'] else None
        session=uuid.uuid4().hex if plan['sources'] else None
        copied=[];uploads=[];origins=[];directory=None;registered=False
        with self.upload_lock:
            try:
                if session:
                    directory=self.private_directory(session);directory.mkdir(parents=True)
                    for slot,source in plan['sources'].items():
                        item=source['item'];identifier=uuid.uuid4().hex
                        path=directory/(identifier+Path(item['path']).suffix.lower())
                        digest=hashlib.sha256();written=0
                        owned={'path':path,'bytes':0,'sha256':digest.hexdigest()}
                        try:
                            with Path(source['path']).open('rb') as reader,path.open('xb') as writer:
                                copied.append(owned)
                                try:
                                    for block in iter(lambda:reader.read(1024**2),b''):
                                        writer.write(block);digest.update(block);written+=len(block)
                                finally:owned.update(bytes=written,sha256=digest.hexdigest())
                        except FileNotFoundError:raise RetryInputsUnavailable([slot]) from None
                        if written!=item['bytes'] or digest.hexdigest()!=item['sha256'] or sha256(path)!=item['sha256']:
                            raise RetryInputsUnavailable([slot])
                        uploads.append((identifier,session,plan['kind'],slot,str(path),written,digest.hexdigest()))
                        origins.append((identifier,item['id']))
                        payload[slot]='upload:'+identifier
                        if isinstance(settings.get('values'),dict):settings['values'][slot]=payload[slot]
                with self.database() as con:
                    if destination:
                        # Reuse only the exact previously granted task folder;
                        # exports still use exclusive creation and never overwrite.
                        con.execute('INSERT INTO destinations VALUES (?,?,?,?,?)',
                            (destination,plan['destination']['path'],plan['kind'],time.time(),job_id))
                    if session:con.execute('INSERT INTO upload_sessions VALUES (?,?,?,?)',(session,plan['kind'],time.time(),job_id))
                    con.executemany('INSERT INTO uploads VALUES (?,?,?,?,?,?,?)',uploads)
                    con.executemany('INSERT INTO retry_sources VALUES (?,?)',origins)
                    con.execute('INSERT INTO settings VALUES (?,?)',(job_id,json.dumps(settings,ensure_ascii=False)))
                registered=True
                yield payload,settings
            except BaseException:
                if registered:
                    with self.database() as con:
                        con.execute('DELETE FROM settings WHERE job_id=?',(job_id,))
                        if destination:con.execute('DELETE FROM destinations WHERE id=? AND job_id=?',(destination,job_id))
                        if session:
                            con.execute('DELETE FROM retry_sources WHERE upload_id IN (SELECT id FROM uploads WHERE destination=?)',(session,))
                            con.execute('DELETE FROM uploads WHERE destination=?',(session,))
                            con.execute('DELETE FROM upload_sessions WHERE id=? AND job_id=?',(session,job_id))
                for item in copied:
                    path=item['path']
                    with contextlib.suppress(OSError,ValueError):
                        safe_directory=self.private_directory(session)
                        if path.parent==safe_directory and path.resolve().parent==safe_directory.resolve() and not path.is_symlink() and path.is_file() and path.stat().st_size==item['bytes'] and sha256(path)==item['sha256']:path.unlink()
                if directory:
                    with contextlib.suppress(OSError):directory.rmdir()
                raise

    def stage(self,token,*,images=False):
        item=self.uploaded(token);source=Path(item['path'])
        category='images' if images else 'indexes' if item['slot']=='index' else 'meshes' if item['kind']=='mesh_cleanup' else 'uploads'
        directory=engine_directory(self.root,category)
        path=directory/('uploaded-'+item['id']+source.suffix.lower())
        if path.is_symlink() or path.resolve()!=path.absolute():raise ValueError('Working attachment folder changed')
        if not path.exists():
            self.check_space(directory,item['bytes'])
            with source.open('rb') as reader,path.open('xb') as writer:shutil.copyfileobj(reader,writer,1024**2)
        if sha256(path)!=item['sha256']:raise ValueError('Working Attachment Copy Changed')
        return path

    def working_paths(self,item):
        folders=('cache/engine-inputs/images','cache/engine-inputs/uploads','cache/engine-inputs/indexes','cache/engine-inputs/meshes',
                 'inputs/images','inputs/uploads','outputs/embeddings','outputs/imports')
        for folder in folders:
            directory=self.root/folder
            if directory.resolve()!=self.root.resolve()/folder:continue
            yield directory/('uploaded-'+item['id']+Path(item['path']).suffix.lower())

    def clean_staging(self,payload):
        # Only exact, hash-matching staging copies owned by these upload tokens.
        # Cleanup is best effort and must not change a successful job's status.
        private_sessions=set()
        for value in payload.values():
            if not isinstance(value,str) or not value.startswith('upload:'):continue
            try:item=self.record('uploads',value[7:])
            except (OSError,ValueError,sqlite3.Error):continue
            with contextlib.suppress(OSError,ValueError,sqlite3.Error):self.clean_working_copy(item)
            try:self.record('upload_sessions',item['destination'])
            except (OSError,ValueError,sqlite3.Error):continue
            private_sessions.add(item['destination'])
        for identifier in private_sessions:
            with self.upload_lock:
                with contextlib.suppress(OSError,ValueError,sqlite3.Error):self.clean_private_uploads(identifier)

    def clean_working_copy(self,item):
        for path in self.working_paths(item):
            if path.is_file() and not path.is_symlink() and sha256(path)==item['sha256']:path.unlink()

    def artifact_path(self,identifier):
        item=self.record('artifacts',identifier)
        for value in (item['path'],item['fallback']):
            path=Path(value)
            try:
                stat=path.stat()
                if not path.is_file() or stat.st_size!=item['bytes']:continue
                key=(str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,item['sha256'])
                with VERIFIED_LOCK:valid=VERIFIED.get(key)
                if valid is None:
                    valid=sha256(path)==item['sha256']
                    with VERIFIED_LOCK:
                        if len(VERIFIED)>256:VERIFIED.clear()
                        VERIFIED[key]=valid
                if valid:return path
            except OSError:continue
        raise FileNotFoundError('Saved Result Is Unavailable. Reconnect Its Drive Or Save The Result Again.')

    def publish(self,job_id,result,*,destination=None):
        with self.database() as con:
            row=con.execute('SELECT path,kind FROM destinations WHERE '+('id=?' if destination else 'job_id=?')+' ORDER BY created DESC LIMIT 1',(destination or job_id,)).fetchone()
        if not row:return result
        folder=Path(row['path'])/'Results'
        files=[];warnings=[]
        for index,item in enumerate(result.get('artifacts',[])):
            source=Path(item['path']).resolve()
            known=False
            with self.database() as con:
                recorded=con.execute('SELECT * FROM artifacts WHERE job_id=? AND (path=? OR fallback=?)',(job_id,str(source),str(source))).fetchone()
            known=bool(recorded)
            if recorded and not source.is_file():source=self.artifact_path(recorded['id'])
            if not source.is_relative_to((self.root/'outputs').resolve()) and not known:raise ValueError('Result Was Not Produced By This Task')
            if not source.is_file() or source.stat().st_size!=item['bytes'] or sha256(source)!=item['sha256']:raise ValueError('Generated Result Changed Before Saving')
            extension=source.suffix.lower()
            if extension not in RESULT_EXTENSIONS:raise ValueError('Unsupported Result File Type')
            label={'.png':'Image','.jpg':'Image','.jpeg':'Image','.webp':'Image','.mp4':'Video','.flac':'Music','.wav':'Audio','.glb':'3D Model','.obj':'3D Model','.txt':'Text','.srt':'Subtitles','.json':'Settings'}.get(extension,'Result')
            if 'landscape' in source.stem.lower():label='Landscape Video'
            if 'portrait' in source.stem.lower():label='Portrait Video'
            if source.name=='story.json':label='Resume Data'
            if source.name=='plan.json':label='Story Plan'
            if source.name=='translation-en.txt':label='English Translation'
            if extension=='.txt' and row['kind']=='text':label='Answer'
            if extension=='.txt' and row['kind']=='asr' and label=='Text':label='Transcript'
            if extension=='.json' and row['kind']=='search':label='Search Results'
            if item.get('label') in RESULT_LABELS:label=item['label']
            target=source
            try:
                self.selected_directory(row)
                if folder.resolve()!=folder.absolute():raise OSError('Selected folder changed')
                folder.mkdir(parents=True,exist_ok=True);self.check_space(folder,item['bytes'])
                if not folder.resolve().is_relative_to(Path(row['path']).resolve()):raise OSError('Selected Folder Changed')
                for number in range(1000):
                    candidate=folder/(label+(f' {number+1}' if number else '')+extension)
                    owned=False
                    try:
                        with source.open('rb') as reader,candidate.open('xb') as writer:
                            owned=True;shutil.copyfileobj(reader,writer,1024**2)
                    except FileExistsError:continue
                    except BaseException:
                        if owned:candidate.unlink(missing_ok=True)
                        raise
                    if sha256(candidate)!=item['sha256']:
                        candidate.unlink();raise OSError('Saved Result Verification Failed')
                    target=candidate;break
                else:raise OSError('Too Many Results With This Name')
            except (OSError,ValueError) as exc:
                warnings.append('Could Not Save To The Selected Folder. Your Generated Result Is Retained; Use Save Results To Choose Another Folder.')
            with self.database() as con:
                existing=con.execute('SELECT * FROM artifacts WHERE job_id=? AND sha256=? AND label=?',(job_id,item['sha256'],label)).fetchone()
                identifier=existing['id'] if existing else uuid.uuid4().hex
                fallback=existing['fallback'] if existing else str(source)
                con.execute('INSERT INTO artifacts VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET path=excluded.path',
                    (identifier,job_id,str(target),fallback,item['bytes'],item['sha256'],label))
            files.append({**item,'path':str(target),'extension':extension,'label':label,'url':'/files/artifacts/'+identifier})
        return {**result,'artifacts':files,'save_folder':str(folder.parent),'storage_warning':' '.join(dict.fromkeys(warnings)) or None}


STORE=FileStore()
