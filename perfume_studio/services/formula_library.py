"""Formula folders and filesystem paths. SQLite IDs survive renames and moves."""
from pathlib import Path
import re


def validate_name(value):
    name=(value or '').strip()
    if not name or name in {'.','..'} or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or name.endswith(('.', ' ')):
        raise ValueError('Use a name without path separators or Windows filename characters.')
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',name,re.I):
        raise ValueError('That name is reserved by Windows.')
    if name.casefold() in {'formula_backup','perfume_studio.db','perfumestudio.log'}:
        raise ValueError('That name is reserved for application data.')
    return name


def folder_parts(db,folder_id):
    parts=[];seen=set()
    while folder_id is not None:
        if folder_id in seen:raise ValueError('Formula folder cycle detected.')
        seen.add(folder_id)
        rows=db.query('SELECT name,parent_id FROM formula_folders WHERE id=?',(folder_id,))
        if not rows:raise ValueError('Formula folder does not exist.')
        parts.insert(0,validate_name(rows[0]['name']));folder_id=rows[0]['parent_id']
    return parts


def folder_path(db,data_dir,folder_id):
    root=Path(data_dir).resolve();target=root.joinpath(*folder_parts(db,folder_id)).resolve()
    if not target.is_relative_to(root):raise ValueError('Folder must remain inside user_data.')
    return target


def create_folder(db,data_dir,name,parent_id=None):
    name=validate_name(name)
    parent=folder_path(db,data_dir,parent_id)
    target=parent/name
    if target.exists():raise ValueError('A folder or file with that name already exists.')
    fid=db.execute('INSERT INTO formula_folders(name,parent_id) VALUES(?,?)',(name,parent_id))
    try:target.mkdir(parents=True)
    except Exception:
        db.execute('DELETE FROM formula_folders WHERE id=?',(fid,));raise
    return fid


def rename_folder(db,data_dir,folder_id,name):
    name=validate_name(name);row=db.query('SELECT * FROM formula_folders WHERE id=?',(folder_id,))[0]
    old=folder_path(db,data_dir,folder_id);new=folder_path(db,data_dir,row['parent_id'])/name
    if new!=old and new.exists():raise ValueError('That folder already exists.')
    db.execute('UPDATE formula_folders SET name=? WHERE id=?',(name,folder_id))
    try:
        if old.exists() and old!=new:old.rename(new)
        elif not new.exists():new.mkdir(parents=True)
        # Update managed paths after the directory move, before syncing recipes.
        root=Path(data_dir).resolve();prefix=old.relative_to(root)
        for item in db.query('SELECT formula_id,relative_path FROM formula_files'):
            relative=Path(item['relative_path'])
            if relative.is_relative_to(prefix):
                changed=new.relative_to(root)/relative.relative_to(prefix)
                db.execute('UPDATE formula_files SET relative_path=? WHERE formula_id=?',(changed.as_posix(),item['formula_id']))
    except Exception:
        db.execute('UPDATE formula_folders SET name=? WHERE id=?',(row['name'],folder_id));raise


def remove_empty_folder(db,data_dir,folder_id):
    if db.query('SELECT id FROM formulas WHERE folder_id=?',(folder_id,)) or db.query('SELECT id FROM formula_folders WHERE parent_id=?',(folder_id,)):
        raise ValueError('Move or remove the contents before removing this folder.')
    path=folder_path(db,data_dir,folder_id)
    if path.exists():path.rmdir()  # Never recursively delete unknown user files.
    db.execute('DELETE FROM formula_folders WHERE id=?',(folder_id,))


def move_folder(db,data_dir,folder_id,parent_id):
    row=db.query('SELECT * FROM formula_folders WHERE id=?',(folder_id,))[0]
    if parent_id==row['parent_id']:return
    cursor=parent_id
    while cursor is not None:
        if cursor==folder_id:raise ValueError('A folder cannot be moved inside itself.')
        cursor=db.query('SELECT parent_id FROM formula_folders WHERE id=?',(cursor,))[0]['parent_id']
    root=Path(data_dir).resolve();old=folder_path(db,root,folder_id)
    new=folder_path(db,root,parent_id)/validate_name(row['name'])
    if new.exists():raise ValueError('The destination already has a folder with this name.')
    moved=False
    try:
        with db.connect() as conn:
            conn.execute('UPDATE formula_folders SET parent_id=? WHERE id=?',(parent_id,folder_id))
            if old.exists():old.rename(new);moved=True
            else:new.mkdir(parents=True)
            prefix=old.relative_to(root)
            for item in conn.execute('SELECT formula_id,relative_path FROM formula_files').fetchall():
                relative=Path(item['relative_path'])
                if relative.is_relative_to(prefix):
                    changed=new.relative_to(root)/relative.relative_to(prefix)
                    conn.execute('UPDATE formula_files SET relative_path=? WHERE formula_id=?',(changed.as_posix(),item['formula_id']))
    except Exception:
        if moved and new.exists() and not old.exists():new.rename(old)
        raise


def copy_formula(db,formula_id,name,folder_id=None):
    name=validate_name(name)
    original=db.query('SELECT * FROM formulas WHERE id=?',(formula_id,))[0]
    with db.connect() as conn:
        fid=conn.execute('INSERT INTO formulas(name,batch_g,fragrance_load_pct,ifra_category,notes,folder_id,kind) VALUES(?,?,?,?,?,?,?)',
            (name,original['batch_g'],original['fragrance_load_pct'],'4',original['notes'],folder_id,original['kind'])).lastrowid
        conn.execute('''INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,disabled,selected_predilution_pct,manual_override_pct,parts,sort_order)
            SELECT ?,material_id,material_name,original_material_name,disabled,selected_predilution_pct,manual_override_pct,parts,sort_order FROM formula_items WHERE formula_id=?''',(fid,formula_id))
    return fid
