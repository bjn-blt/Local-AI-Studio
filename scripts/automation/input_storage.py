"""Private engine staging; legacy inputs are read only on an explicit selection."""
import hashlib
from pathlib import Path
import shutil

from platform_runtime import ROOT
CATEGORIES=frozenset(('images','uploads','indexes','meshes'))


def is_project_input(path,root=ROOT,category='uploads'):
    """Canonical legacy roots retain compatibility without granting junction targets."""
    root=Path(root).resolve();path=Path(path).resolve()
    for name in ('inputs','outputs'):
        directory=root/name
        if directory.resolve()==directory and path.is_relative_to(directory):return True
    return is_engine_input(path,root,category)


def is_engine_input(path,root=ROOT,category='images'):
    if category not in CATEGORIES:return False
    directory=Path(root).resolve()/'cache/engine-inputs'/category
    path=Path(path)
    return directory.resolve()==directory and path.resolve()==path.absolute() and path.parent==directory


def engine_directory(root=ROOT,category='images'):
    if category not in CATEGORIES:raise ValueError('Unsupported input category')
    root=Path(root).resolve()
    directory=root/'cache/engine-inputs'/category
    if directory.resolve()!=directory:raise ValueError('Engine input folder changed')
    directory.mkdir(parents=True,exist_ok=True)
    return directory


def image_path(name,root=ROOT):
    """Resolve one engine filename, copying an explicit legacy selection if needed."""
    if not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name or ':' in name or name in ('','.','..'):
        raise ValueError('Use an uploaded image filename')
    root=Path(root).resolve();directory=engine_directory(root);target=directory/name
    if target.is_symlink() or target.resolve()!=target:raise ValueError('Engine input file changed')
    source=root/'inputs/images'/name
    if target.is_file():
        if source.resolve()==source and source.is_file():
            with source.open('rb') as original,target.open('rb') as cached:
                if hashlib.file_digest(original,'sha256').digest()!=hashlib.file_digest(cached,'sha256').digest():
                    raise ValueError('Legacy image changed. Select it again in Studio or use a new filename.')
        return target
    if source.resolve()!=source or not source.is_file():raise ValueError('Choose the image file again')
    # Compatibility for explicit old CLI/history inputs, never a directory scan.
    owned=False
    try:
        with source.open('rb') as reader,target.open('xb') as writer:
            owned=True;shutil.copyfileobj(reader,writer,1024**2)
        with source.open('rb') as original,target.open('rb') as copied:
            if hashlib.file_digest(original,'sha256').digest()!=hashlib.file_digest(copied,'sha256').digest():
                raise ValueError('Input changed while being copied')
    except BaseException:
        if owned:target.unlink(missing_ok=True)
        raise
    return target
