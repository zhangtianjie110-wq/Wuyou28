"""Account identities live centrally; private workspaces live in separate databases."""
import hashlib
import hmac
import json
import re
import secrets
import time
from . import limits


def hashed(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


class AccountStore:
    def migrate_accounts(self):
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    salt TEXT NOT NULL, password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user', disabled INTEGER NOT NULL DEFAULT 0,
                    created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS invitations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code_hash TEXT NOT NULL UNIQUE, created_by INTEGER NOT NULL,
                    created REAL NOT NULL, expires REAL NOT NULL,
                    used_by INTEGER, used_at REAL);
                CREATE TABLE IF NOT EXISTS vip_memberships (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id),
                    expires REAL NOT NULL);
            ''')
            if 'user_id' not in {r['name'] for r in db.execute('PRAGMA table_info(sessions)')}:
                db.execute('ALTER TABLE sessions ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1')
            if 'referrer_id' not in {r['name'] for r in db.execute('PRAGMA table_info(users)')}:
                db.execute('ALTER TABLE users ADD COLUMN referrer_id INTEGER REFERENCES users(id)')
            legacy=db.execute("SELECT value FROM config WHERE key='admin'").fetchone()
            if legacy and not db.execute('SELECT 1 FROM users WHERE id=1').fetchone():
                data=json.loads(legacy['value'])
                db.execute("INSERT INTO users(id,username,salt,password_hash,role,created) VALUES(1,'admin',?,?,'admin',?)",
                           (data['salt'],data['hash'],time.time()))

    @staticmethod
    def username(value):
        value=value.strip().lower()
        if not re.fullmatch(r'[a-z][a-z0-9_]{4,11}',value):
            raise ValueError('账号需为5～12位字母、数字或下划线，以字母开头')
        return value

    @staticmethod
    def credentials(password):
        limits.password(password)
        salt=secrets.token_hex(16)
        return salt,hashed(password,salt)

    def user(self, identity):
        with self.connect() as db:
            row=db.execute('SELECT u.id,u.username,u.role,u.disabled,u.created,COALESCE(v.expires,0) AS vip_expires '
                           'FROM users u LEFT JOIN vip_memberships v ON v.user_id=u.id WHERE u.id=?',(identity,)).fetchone()
        return {**dict(row),'is_vip':row['vip_expires']>time.time()} if row else None

    def users(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT id,username,role,disabled,created FROM users ORDER BY id')]

    def account_profile(self, identity):
        user = self.user(identity)
        if user is None:
            raise ValueError('账号不存在')
        saved = self.get('account_profile:'+str(identity), {})
        return {'nickname':saved.get('nickname') or user['username'], 'avatar_image':saved.get('avatar_image', '')}

    def save_account_profile(self, identity, nickname, avatar_image=None):
        from .profile import normalize_avatar
        nickname = limits.nickname(nickname)
        avatar = normalize_avatar(avatar_image) if avatar_image is not None else None
        profile = self.account_profile(identity)
        profile['nickname'] = nickname
        if avatar is not None:
            profile['avatar_image'] = avatar
        self.put('account_profile:'+str(identity), profile)
        return profile

    def set_password(self,password):
        salt,encoded=self.credentials(password)
        with self.connect() as db:
            db.execute("INSERT INTO users(id,username,salt,password_hash,role,created) VALUES(1,'admin',?,?,'admin',?) "
                       'ON CONFLICT(id) DO UPDATE SET salt=excluded.salt,password_hash=excluded.password_hash',
                       (salt,encoded,time.time()))
            db.execute('INSERT OR REPLACE INTO config VALUES(?,?)',('admin',json.dumps({'salt':salt,'hash':encoded})))
            db.execute('DELETE FROM sessions WHERE user_id=1')

    def authenticate_user(self,username,password):
        with self.connect() as db:
            row=db.execute('SELECT * FROM users WHERE username=? COLLATE NOCASE',(username.strip(),)).fetchone()
        encoded=hashed(password,row['salt'] if row else '0'*32)
        if not row or not hmac.compare_digest(encoded,row['password_hash']) or row['disabled']:
            return None
        return self.user(row['id'])

    def authenticate(self,password):
        return bool(self.authenticate_user('admin',password))

    def change_user_password(self,identity,password):
        if identity==1:
            self.set_password(password)
            return
        salt,encoded=self.credentials(password)
        with self.connect() as db:
            if not db.execute('UPDATE users SET salt=?,password_hash=? WHERE id=?',(salt,encoded,identity)).rowcount:
                raise ValueError('账号不存在')
            db.execute('DELETE FROM sessions WHERE user_id=?',(identity,))

    def disable_user(self,identity,disabled):
        if identity==1:
            raise ValueError('不能禁用管理员账号')
        with self.connect() as db:
            if not db.execute('UPDATE users SET disabled=? WHERE id=?',(int(disabled),identity)).rowcount:
                raise ValueError('账号不存在')
            if disabled:db.execute('DELETE FROM sessions WHERE user_id=?',(identity,))

    def invite(self,creator):
        code=secrets.token_urlsafe(18)
        now=time.time()
        with self.connect() as db:
            identity=db.execute('INSERT INTO invitations(code_hash,created_by,created,expires) VALUES(?,?,?,?)',
                                (token_hash(code),creator,now,now+7*86400)).lastrowid
        return {'id':identity,'code':code,'created':now,'expires':now+7*86400}

    def invitations(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT i.id,i.created,i.expires,u.username AS used_by,i.used_at '
                       'FROM invitations i LEFT JOIN users u ON u.id=i.used_by ORDER BY i.id DESC')]

    def revoke_invitation(self, identity):
        with self.connect() as db:
            if not db.execute('UPDATE invitations SET expires=0 WHERE id=? AND used_by IS NULL AND expires>?',
                              (identity,time.time())).rowcount:
                raise ValueError('邀请码不存在、已使用或已失效')

    def register(self,username,password,invitation='',referrer=''):
        username=self.username(username)
        referrer=referrer.strip()
        if referrer and not re.fullmatch(r'(?:[A-Za-z][A-Za-z0-9_]{4,11}|[0-9]{1,19})',referrer):
            raise ValueError('请输入有效的推荐人账号或ID')
        if referrer.isascii() and referrer.isdigit() and not 0<int(referrer)<=9223372036854775807:
            raise ValueError('请输入有效的推荐人账号或ID')
        if referrer.lower()==username:
            raise ValueError('推荐ID不能填写自己的账号')
        salt,encoded=self.credentials(password)
        now=time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            invite=None
            # Older clients may still supply an invitation; public registration
            # does not require one or create one behind the user's back.
            if invitation.strip():
                invite=db.execute('SELECT id FROM invitations WHERE code_hash=? AND used_by IS NULL AND expires>?',
                                  (token_hash(invitation.strip()),now)).fetchone()
                if not invite:raise ValueError('邀请码无效、已使用或已过期')
            if db.execute('SELECT 1 FROM users WHERE username=?',(username,)).fetchone():
                raise ValueError('该账号已被注册')
            referrer_id=None
            if referrer:
                column,value=('id',int(referrer)) if referrer.isascii() and referrer.isdigit() else ('username',referrer)
                recommended=db.execute(f'SELECT id FROM users WHERE {column}=? AND disabled=0',(value,)).fetchone()
                if not recommended:raise ValueError('推荐人账号或ID无效，请核对后重试')
                referrer_id=recommended['id']
            identity=db.execute('INSERT INTO users(username,salt,password_hash,created,referrer_id) VALUES(?,?,?,?,?)',
                                (username,salt,encoded,now,referrer_id)).lastrowid
            if invite:
                db.execute('UPDATE invitations SET used_by=?,used_at=? WHERE id=?',(identity,now,invite['id']))
        return self.user(identity)

    def create_session(self,user_id=1,remember=True):
        token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE expires<?',(time.time(),))
            db.execute('INSERT INTO sessions(token,csrf,expires,user_id) VALUES(?,?,?,?)',
                       (token_hash(token),csrf,time.time()+(7*86400 if remember else 86400),user_id))
        return token,csrf

    def session(self,token):
        if not token or len(token)>128:return None
        with self.connect() as db:
            row=db.execute('SELECT s.* FROM sessions s JOIN users u ON u.id=s.user_id '
                           'WHERE s.token=? AND s.expires>? AND u.disabled=0',(token_hash(token),time.time())).fetchone()
        return dict(row) if row else None

    def logout(self,token):
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE token=?',(token_hash(token),))
