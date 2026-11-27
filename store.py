import hashlib
import json
import re
import secrets
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation


SHOP_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
SESSION_DAYS = 14
SESSION_SECONDS = SESSION_DAYS * 24 * 60 * 60
CONFIRMATION_SECONDS = 15 * 60
PASSWORD_ITERATIONS = 600_000
DEMO_PRODUCTS = (
    ('Rice', 'kg', 40, 8, 42, ('rice', 'chawal', 'chaval', 'chaawal', 'चावल')),
    ('Wheat Flour', 'kg', 30, 6, 34, ('wheat flour', 'atta', 'aata', 'आटा', 'गेहूं का आटा')),
    ('Sugar', 'kg', 22, 5, 38, ('sugar', 'chini', 'cheeni', 'चीनी')),
    ('Mustard Oil', 'L', 13, 4, 115, ('mustard oil', 'tel', 'sarson ka tel', 'सरसों का तेल', 'तेल')),
    ('Tea', 'kg', 4, 2, 145, ('tea', 'chai', 'chai patti', 'चाय', 'चाय पत्ती')),
    ('Lentils', 'kg', 20, 5, 84, ('lentils', 'dal', 'daal', 'दाल')),
)
DEMO_SALES = ((15, 900), (12, 600), (18, 900), (10, 1500), (2, 450), (5, 500))
DEMO_CUSTOMERS = {'रमेश': 'Ramesh', 'सीता': 'Sita', 'इमरान': 'Imran'}
UNIT_NAMES = {
    'kg': ('kg', 'kgs', 'kilo', 'kilogram', 'kilograms', 'किलो', 'किलोग्राम'),
    'g': ('g', 'gm', 'gram', 'grams', 'ग्राम'),
    'L': ('l', 'ltr', 'litre', 'litres', 'liter', 'liters', 'लीटर', 'लिटर'),
    'ml': ('ml', 'millilitre', 'milliliter', 'मिलीलीटर'),
    'pcs': ('pc', 'pcs', 'piece', 'pieces', 'unit', 'units', 'पीस', 'नग'),
    'pack': ('pack', 'packs', 'packet', 'packets', 'पैक', 'पैकेट'),
    'bag': ('bag', 'bags', 'sack', 'sacks', 'बोरी'),
    'bottle': ('bottle', 'bottles', 'बोतल'),
    'dozen': ('dozen', 'दर्जन'),
}
UNIT_CONVERSIONS = {('g', 'kg'): Decimal('.001'), ('kg', 'g'): Decimal(1000),
                    ('ml', 'L'): Decimal('.001'), ('L', 'ml'): Decimal(1000)}


class AppError(ValueError):
    def __init__(self, message, code='invalid_input', status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def connect(path):
    database = sqlite3.connect(path, timeout=10, isolation_level=None)
    database.row_factory = sqlite3.Row
    database.execute('PRAGMA foreign_keys = ON')
    return database


def initialize(path):
    database = connect(path)
    try:
        database.executescript('''
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE,
                salt TEXT,
                password_hash TEXT,
                demo INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL,
                unit TEXT NOT NULL,
                aliases TEXT NOT NULL DEFAULT '[]',
                UNIQUE (user_id, name_key)
            );
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL CHECK (kind IN ('sale', 'expense', 'credit', 'repayment', 'stock')),
                product_id INTEGER REFERENCES products(id),
                quantity INTEGER,
                amount INTEGER,
                customer TEXT,
                note TEXT,
                cost_price INTEGER,
                threshold INTEGER,
                created_at TEXT NOT NULL,
                voided INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS shop_transactions ON transactions(user_id, id);
            CREATE TABLE IF NOT EXISTS confirmations (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                proposal TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            );
        ''')
    finally:
        database.close()


@contextmanager
def write(database):
    database.execute('BEGIN IMMEDIATE')
    try:
        yield
    except BaseException:
        database.rollback()
        raise
    else:
        database.commit()


def name_key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def description(value, label, length, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise AppError(f'Enter {label}.')
        return None
    if not isinstance(value, str) or len(value.strip()) > length or any(ord(c) < 32 or is_surrogate(c) for c in value):
        raise AppError(f'Enter {label} using up to {length} characters.')
    return ' '.join(value.split())


def scaled(value, multiplier, label, zero_allowed=False):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or not 0 <= number <= 100_000_000:
            raise InvalidOperation
        converted = number * multiplier
        if converted != converted.to_integral_value() or (converted == 0 and not zero_allowed):
            raise InvalidOperation
        return int(converted)
    except (InvalidOperation, ValueError):
        raise AppError(f'Enter a valid {label} with up to {len(str(multiplier)) - 1} decimal places.') from None


def unscale(value, multiplier):
    if value is None:
        return None
    return value // multiplier if value % multiplier == 0 else value / multiplier


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), PASSWORD_ITERATIONS).hex()


def is_surrogate(character):
    return '\ud800' <= character <= '\udfff'


def session_hash(cookie):
    return hashlib.sha256(cookie.encode()).hexdigest()


def start_session(database, user_id):
    moment = int(time.time())
    database.execute('DELETE FROM sessions WHERE expires_at <= ?', (moment,))
    token = secrets.token_urlsafe(32)
    database.execute('INSERT INTO sessions VALUES (?, ?, ?)', (session_hash(token), user_id, moment + SESSION_SECONDS))
    database.execute('DELETE FROM users WHERE demo = 1 AND id NOT IN (SELECT user_id FROM sessions)')
    return token


def current_user(database, token):
    if not token:
        return None
    return database.execute('''
        SELECT users.* FROM users JOIN sessions ON sessions.user_id = users.id
        WHERE sessions.id = ? AND sessions.expires_at > ?
    ''', (session_hash(token), int(time.time()))).fetchone()


def sign_up(database, fields, old_token):
    name = description(fields.get('name'), 'your shop or account name', 80, required=True)
    email = description(fields.get('email'), 'your email address', 254, required=True).lower()
    password = fields.get('password')
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise AppError('Enter a valid email address.')
    if not isinstance(password, str) or not 8 <= len(password) <= 256 or any(map(is_surrogate, password)):
        raise AppError('Choose a password with at least 8 characters.')
    salt = secrets.token_hex(16)
    hashed = password_hash(password, salt)
    with write(database):
        if database.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone():
            raise AppError('An account already uses that email address.', 'email_in_use', 409)
        user_id = database.execute('''
            INSERT INTO users (name, email, salt, password_hash) VALUES (?, ?, ?, ?)
        ''', (name, email, salt, hashed)).lastrowid
        token = start_session(database, user_id)
        end_session(database, old_token)
    return token


def sign_in(database, fields, old_token):
    email = fields.get('email')
    password = fields.get('password')
    if (not isinstance(email, str) or not isinstance(password, str) or len(email) > 254 or len(password) > 256
            or any(map(is_surrogate, email)) or any(map(is_surrogate, password))):
        raise AppError('Email or password is incorrect.', 'invalid_credentials', 401)
    user = database.execute('SELECT * FROM users WHERE email = ?', (email.strip().lower(),)).fetchone()
    salt = user['salt'] if user else '0' * 32
    hashed = password_hash(password, salt)
    if not user or not secrets.compare_digest(user['password_hash'], hashed):
        raise AppError('Email or password is incorrect.', 'invalid_credentials', 401)
    with write(database):
        token = start_session(database, user['id'])
        end_session(database, old_token)
    return token


def end_session(database, token):
    if token:
        database.execute('DELETE FROM sessions WHERE id = ?', (session_hash(token),))


def start_demo(database, old_token, reset=False):
    with write(database):
        existing = current_user(database, old_token)
        if reset and (existing is None or not existing['demo']):
            raise AppError('Start a demo before resetting the sample data.', 'demo_required', 403)
        if not reset and existing and existing['demo']:
            database.execute('UPDATE sessions SET expires_at = ? WHERE id = ?',
                             (int(time.time()) + SESSION_SECONDS, session_hash(old_token)))
            return old_token
        user_id = database.execute("INSERT INTO users (name, demo) VALUES ('Patel Kirana Store', 1)").lastrowid
        token = start_session(database, user_id)
        seed_demo(database, user_id)
        end_session(database, old_token)
        if reset:
            database.execute('DELETE FROM users WHERE id = ?', (existing['id'],))
    return token


def now_string():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def seed_demo(database, user_id):
    now = datetime.now(timezone.utc)
    day_start = now.astimezone(SHOP_TIMEZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    earlier = (day_start - timedelta(days=1)).astimezone(timezone.utc).isoformat(timespec='seconds')
    demo_products = []
    for name, unit, stock, threshold, cost, aliases in DEMO_PRODUCTS:
        product_id = database.execute('''
            INSERT INTO products (user_id, name, name_key, unit, aliases) VALUES (?, ?, ?, ?, ?)
        ''', (user_id, name, name_key(name), unit, json.dumps(aliases, ensure_ascii=False))).lastrowid
        demo_products.append(product_id)
        insert_transaction(database, user_id, {'kind': 'stock', 'product_id': product_id,
                           'quantity': stock * 1000, 'threshold': threshold * 1000, 'cost_price': cost * 100,
                           'note': 'Opening stock'}, earlier)
    todays_rows = [{'kind': 'sale', 'product_id': product_id, 'quantity': quantity * 1000, 'amount': amount * 100}
                  for product_id, (quantity, amount) in zip(demo_products, DEMO_SALES)]
    todays_rows.extend([
        {'kind': 'expense', 'amount': 18000, 'note': 'Shop delivery'},
        {'kind': 'credit', 'amount': 150000, 'customer': 'Ramesh'},
        {'kind': 'credit', 'amount': 90000, 'customer': 'Sita'},
        {'kind': 'repayment', 'amount': 30000, 'customer': 'Ramesh'},
        {'kind': 'expense', 'amount': 12000, 'note': 'Paper bags'},
        {'kind': 'credit', 'amount': 40000, 'customer': 'Imran'},
    ])
    for index, fields in enumerate(todays_rows):
        event_time = max(day_start, now - timedelta(minutes=(len(todays_rows) - index) * 7))
        insert_transaction(database, user_id, fields, event_time.astimezone(timezone.utc).isoformat(timespec='seconds'))


def insert_transaction(database, user_id, fields, created_at):
    database.execute('''
        INSERT INTO transactions (user_id, kind, product_id, quantity, amount, customer, note, cost_price, threshold,
                                  created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (user_id, fields['kind'], fields.get('product_id'), fields.get('quantity'), fields.get('amount'),
          fields.get('customer'), fields.get('note'), fields.get('cost_price'), fields.get('threshold'), created_at))


def all_products(database, user_id):
    return database.execute('SELECT * FROM products WHERE user_id = ? ORDER BY name COLLATE NOCASE', (user_id,)).fetchall()


def active_transactions(database, user_id):
    return database.execute('''
        SELECT * FROM transactions WHERE user_id = ? AND voided = 0 ORDER BY id
    ''', (user_id,)).fetchall()


def product_snapshot(products, transactions, validate=False):
    stock = {row['id']: {'quantity': 0, 'cost': 0, 'threshold': 0} for row in products}
    names = {row['id']: row['name'] for row in products}
    customers = {}
    unit_costs = {}
    active_products = set()
    for row in transactions:
        kind, product_id = row['kind'], row['product_id']
        if product_id is not None:
            product = stock[product_id]
            active_products.add(product_id)
            if kind == 'stock':
                product['quantity'] += row['quantity']
                if row['cost_price'] is not None:
                    product['cost'] = row['cost_price']
                if row['threshold'] is not None:
                    product['threshold'] = row['threshold']
            elif kind in ('sale', 'credit'):
                product['quantity'] -= row['quantity']
                unit_costs[row['id']] = product['cost']
                if validate and product['quantity'] < 0:
                    message = f'This change would leave insufficient stock for {names[product_id]}.'
                    raise AppError(message, 'stock_too_low', 409)
        if kind in ('credit', 'repayment'):
            customer = row['customer']
            balance = customers.setdefault(name_key(customer), {'name': customer, 'balance': 0})
            change = row['amount'] if kind == 'credit' else -row['amount']
            balance['balance'] += change
            if validate and balance['balance'] < 0:
                raise AppError(f'This change exceeds {balance["name"]}’s outstanding balance.', 'credit_too_low', 409)
    return stock, active_products, customers, unit_costs


def validate_shop(database, user_id):
    product_snapshot(all_products(database, user_id), active_transactions(database, user_id), validate=True)


def transaction_view(row, products):
    product = products.get(row['product_id'])
    return {
        'id': row['id'], 'kind': row['kind'], 'product_id': row['product_id'],
        'product': product['name'] if product else None, 'unit': product['unit'] if product else None,
        'quantity': unscale(row['quantity'], 1000), 'amount': unscale(row['amount'], 100),
        'customer': row['customer'], 'note': row['note'], 'cost_price': unscale(row['cost_price'], 100),
        'threshold': unscale(row['threshold'], 1000), 'created_at': row['created_at'],
    }


def shop_state(database, user):
    today = datetime.now(SHOP_TIMEZONE).date()
    state = {'user': None, 'metrics': {'sales': 0, 'expenses': 0, 'profit': 0, 'credit': 0, 'low_stock': 0},
             'products': [], 'customers': [], 'transactions': [], 'recommendations': [], 'date': today.isoformat()}
    if user is None:
        return state
    user_id = user['id']
    database.execute('BEGIN')
    try:
        all_items = all_products(database, user_id)
        rows = active_transactions(database, user_id)
    finally:
        database.rollback()
    stock, active_products, customers, unit_costs = product_snapshot(all_items, rows)
    sales = expenses = costs = 0
    for row in rows:
        if datetime.fromisoformat(row['created_at']).astimezone(SHOP_TIMEZONE).date() != today:
            continue
        if row['kind'] == 'sale':
            sales += row['amount']
            costs += (unit_costs.get(row['id'], 0) * row['quantity'] + 500) // 1000
        elif row['kind'] == 'expense':
            expenses += row['amount']
    state['user'] = {'name': user['name'], 'email': user['email'], 'demo': bool(user['demo'])}
    products_by_id = {item['id']: item for item in all_items}
    state['transactions'] = [transaction_view(row, products_by_id) for row in reversed(rows)]
    recommendations = state['recommendations']
    for row in all_items:
        if row['id'] not in active_products:
            continue
        item = stock[row['id']]
        product = {'id': row['id'], 'name': row['name'], 'unit': row['unit'], 'aliases': json.loads(row['aliases']),
                   'stock': unscale(item['quantity'], 1000), 'threshold': unscale(item['threshold'], 1000),
                   'cost_price': unscale(item['cost'], 100)}
        state['products'].append(product)
        if product['stock'] <= product['threshold']:
            recommendations.append({'key': 'restock', 'product': product['name'], 'stock': product['stock'],
                                    'unit': product['unit']})
    low_stock_count = len(recommendations)
    balances = sorted(customers.values(), key=lambda item: (-item['balance'], name_key(item['name'])))
    state['customers'] = [{'name': item['name'], 'balance': unscale(item['balance'], 100)} for item in balances]
    if balances and balances[0]['balance'] > 0:
        recommendations.append({'key': 'collect_credit', 'customer': balances[0]['name'],
                                'amount': unscale(balances[0]['balance'], 100)})
    if expenses and (not sales or expenses * 4 >= sales):
        recommendations.append({'key': 'review_expenses', 'amount': unscale(expenses, 100)})
    state['metrics'] = {'sales': unscale(sales, 100), 'expenses': unscale(expenses, 100),
                        'profit': unscale(sales - costs - expenses, 100), 'low_stock': low_stock_count,
                        'credit': unscale(sum(item['balance'] for item in balances), 100)}
    return state


def find_product(products, product_id, product_name):
    if product_id is not None:
        if isinstance(product_id, bool) or not isinstance(product_id, int):
            raise AppError('Choose a valid product.')
        product = next((row for row in products if row['id'] == product_id), None)
        if product is None:
            raise AppError('That product is unavailable in your shop.')
        return product
    if product_name:
        key = name_key(product_name)
        return next((row for row in products if key in {row['name_key'], *(name_key(alias)
                           for alias in json.loads(row['aliases']))}), None)
    return None


def standard_unit(unit):
    for canonical, aliases in UNIT_NAMES.items():
        if name_key(unit) in aliases:
            return canonical
    raise AppError('Use a supported unit such as kg, g, L, ml, pcs or pack.')


def normalize_customer(customer, user):
    if customer and user['demo']:
        return DEMO_CUSTOMERS.get(name_key(customer), customer)
    return customer


def normalize_proposal(database, user, fields):
    if not isinstance(fields, dict):
        raise AppError('Enter a complete transaction.')
    kind = fields.get('kind')
    if kind not in ('sale', 'expense', 'credit', 'repayment', 'stock'):
        raise AppError('That transaction type is unavailable.')
    note = description(fields.get('note'), 'a note', 160)
    proposal = {'kind': kind, 'note': note}
    if kind != 'stock':
        proposal['amount'] = scaled(fields.get('amount'), 100, 'amount')
    if kind in ('credit', 'repayment'):
        customer = description(fields.get('customer'), 'the customer name', 80, required=True)
        proposal['customer'] = normalize_customer(customer, user)
    product_fields = ('product_id', 'product', 'quantity')
    with_product = kind in ('sale', 'stock') or (kind == 'credit' and any(fields.get(field) is not None
                   for field in product_fields))
    if not with_product:
        return proposal
    product_name = description(fields.get('product'), 'the product name', 80)
    product = find_product(all_products(database, user['id']), fields.get('product_id'), product_name)
    unit = description(fields.get('unit'), 'the stock unit', 20)
    if product is None and kind != 'stock':
        raise AppError('Add this product to your stock before recording a sale for it.')
    if product is None and not product_name:
        raise AppError('Enter the product name.')
    stock_unit = product['unit'] if product is not None else standard_unit(unit or 'pcs')
    input_unit = standard_unit(unit) if unit else stock_unit
    quantity = fields.get('quantity')
    conversion = Decimal(1)
    if input_unit != stock_unit:
        conversion = UNIT_CONVERSIONS.get((input_unit, stock_unit))
        if conversion is None:
            raise AppError(f'Use {stock_unit} when recording this product.')
        try:
            quantity = Decimal(str(quantity)) * conversion
        except InvalidOperation:
            raise AppError('Enter a valid stock quantity.') from None
    proposal.update({'product_id': product['id'] if product is not None else None,
                     'product': product['name'] if product is not None else product_name, 'unit': stock_unit,
                     'quantity': scaled(quantity, 1000, 'quantity')})
    if kind == 'stock':
        if fields.get('cost_price') is not None:
            try:
                cost = Decimal(str(fields['cost_price'])) / conversion
            except InvalidOperation:
                raise AppError('Enter a valid cost per unit.') from None
            proposal['cost_price'] = scaled(cost, 100, f'cost per {stock_unit}', zero_allowed=True)
        if fields.get('threshold') is not None:
            try:
                threshold = Decimal(str(fields['threshold'])) * conversion
            except InvalidOperation:
                raise AppError('Enter a valid low stock threshold.') from None
            proposal['threshold'] = scaled(threshold, 1000, 'low stock threshold', zero_allowed=True)
    return proposal


def proposal_view(proposal):
    result = dict(proposal)
    for key, multiplier in (('amount', 100), ('quantity', 1000), ('cost_price', 100), ('threshold', 1000)):
        if key in result:
            result[key] = unscale(result[key], multiplier)
    return result


def save_confirmation(database, user, token, fields):
    proposal = normalize_proposal(database, user, fields)
    confirmation_id = secrets.token_urlsafe(24)
    moment = int(time.time())
    with write(database):
        if current_user(database, token) is None:
            raise AppError('Sign in or start a demo to continue.', 'auth_required', 401)
        database.execute('DELETE FROM confirmations WHERE expires_at <= ? OR session_id = ?',
                         (moment, session_hash(token)))
        database.execute('INSERT INTO confirmations VALUES (?, ?, ?, ?)',
                         (confirmation_id, session_hash(token), json.dumps(proposal_view(proposal)),
                          moment + CONFIRMATION_SECONDS))
    return proposal_view(proposal), confirmation_id


def cancel_confirmation(database, token, confirmation_id):
    if isinstance(confirmation_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{32}', confirmation_id):
        database.execute('DELETE FROM confirmations WHERE id = ? AND session_id = ?',
                         (confirmation_id, session_hash(token)))


def ensure_product(database, user_id, proposal):
    if 'product' in proposal and proposal.get('product_id') is None:
        name = proposal['product']
        proposal['product_id'] = database.execute('''
            INSERT INTO products (user_id, name, name_key, unit, aliases) VALUES (?, ?, ?, ?, ?)
        ''', (user_id, name, name_key(name), proposal['unit'], json.dumps([name], ensure_ascii=False))).lastrowid


def commit_confirmation(database, user, token, confirmation_id):
    if not isinstance(confirmation_id, str) or len(confirmation_id) > 60:
        raise AppError('Request a new confirmation and try again.', 'confirmation_expired', 409)
    with write(database):
        pending = database.execute('''
            SELECT confirmations.proposal FROM confirmations
            JOIN sessions ON sessions.id = confirmations.session_id
            WHERE confirmations.id = ? AND confirmations.session_id = ? AND sessions.user_id = ?
              AND confirmations.expires_at > ? AND sessions.expires_at > ?
        ''', (confirmation_id, session_hash(token), user['id'], int(time.time()), int(time.time()))).fetchone()
        if not pending:
            raise AppError('Request a new confirmation and try again.', 'confirmation_expired', 409)
        user_id = user['id']
        proposal = normalize_proposal(database, user, json.loads(pending['proposal']))
        ensure_product(database, user_id, proposal)
        insert_transaction(database, user_id, proposal, now_string())
        validate_shop(database, user_id)
        database.execute('DELETE FROM confirmations WHERE id = ?', (confirmation_id,))


def change_transaction(database, user, token, record_id, action, fields):
    if fields.get('confirm') is not True:
        raise AppError('Confirm the transaction change first.')
    if record_id > 2**63 - 1:
        raise AppError('That transaction could not be found.', 'transaction_not_found', 404)
    user_id = user['id']
    with write(database):
        if current_user(database, token) is None:
            raise AppError('Sign in or start a demo to continue.', 'auth_required', 401)
        record = database.execute('''
            SELECT * FROM transactions WHERE id = ? AND user_id = ? AND voided = 0
        ''', (record_id, user_id)).fetchone()
        if record is None:
            raise AppError('That transaction could not be found.', 'transaction_not_found', 404)
        if action == 'undo':
            database.execute('UPDATE transactions SET voided = 1 WHERE id = ?', (record_id,))
        else:
            products = {row['id']: row for row in all_products(database, user_id)}
            updated = transaction_view(record, products)
            for field in ('product_id', 'product', 'unit', 'quantity', 'amount', 'customer', 'note', 'cost_price', 'threshold'):
                if field in fields:
                    updated[field] = fields[field]
            if 'product' in fields and 'product_id' not in fields:
                updated['product_id'] = None
            if 'product_id' in fields and 'product' not in fields:
                updated['product'] = None
            proposal = normalize_proposal(database, user, updated)
            ensure_product(database, user_id, proposal)
            database.execute('''
                UPDATE transactions SET product_id = ?, quantity = ?, amount = ?, customer = ?, note = ?,
                                        cost_price = ?, threshold = ? WHERE id = ?
            ''', (proposal.get('product_id'), proposal.get('quantity'), proposal.get('amount'), proposal.get('customer'),
                  proposal.get('note'), proposal.get('cost_price'), proposal.get('threshold'), record_id))
        validate_shop(database, user_id)
