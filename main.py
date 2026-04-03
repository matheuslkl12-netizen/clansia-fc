from flask import Flask, render_template, request, jsonify, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, login_required, login_user, logout_user, current_user
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta, timezone
import os
import requests
from functools import wraps

app = Flask(__name__, static_folder=os.getcwd(), static_url_path='')
CORS(app)

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'chave-secreta-padrao-mude-em-producao')
API_AUTH_TOKEN = os.environ.get('API_AUTH_TOKEN', 'SIA-SECRET-TOKEN-2024')

# Configuração do Banco de Dados para Produção (PostgreSQL ou SQLite)
db_url = os.environ.get('DATABASE_URL', 'sqlite:///' + os.path.join(os.getcwd(), 'dayz_clan.db'))
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# Configurações Fixas
FIXED_SORTEIO_WEBHOOK = "https://discord.com/api/webhooks/1487530119877623980/-QQRqQPrhYyVqzV85ytXVlTW6qT0n8GKddfLXC8L7QUZfR24V2Ur6CxuZ6B9xNdk9LL6"
FIXED_MARKET_WEBHOOK = "https://discord.com/api/webhooks/1487549313889472512/Gd2-f39TOdvwNoFJUWvG9H79gpffVFqRxqiC4NJYuOdCIHscKNdyDkZvHt2SuK6e2mH1"
FIXED_REGISTRY_WEBHOOK = "https://discord.com/api/webhooks/1489307918993068113/tuBU1SHO9mJsvR7kfChbybdgi-KjG7UVlJGxEPxQe5f1Wg3cGe3e1AWht9XOHlXxgmye"

# Helper for UTC now
def get_now():
    return datetime.now(timezone.utc)

# ========== MODELS ==========

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    clan_tag = db.Column(db.String(10), default='$!A')
    is_admin = db.Column(db.Boolean, default=False)
    is_moderator = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    discord_username = db.Column(db.String(100), nullable=True)
    discord_id = db.Column(db.String(30), nullable=True)
    is_discord_verified = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=get_now)
    last_login = db.Column(db.DateTime)
    restricted_from_legendary = db.Column(db.Boolean, default=False)
    
    # Relacionamentos
    listings = db.relationship('MarketplaceListing', backref='seller_user', cascade='all, delete-orphan', lazy=True)
    transactions_as_buyer = db.relationship('Transaction', 
                                          foreign_keys='Transaction.buyer_id',
                                          backref='buyer_user',
                                          cascade='all, delete-orphan',
                                          lazy=True)
    transactions_as_seller = db.relationship('Transaction', 
                                           foreign_keys='Transaction.seller_id',
                                           backref='seller_user',
                                           cascade='all, delete-orphan',
                                           lazy=True)
    participants = db.relationship('SorteioParticipante', 
                                 foreign_keys='SorteioParticipante.user_id',
                                 backref='user',
                                 cascade='all, delete-orphan',
                                 lazy=True)
    added_participants = db.relationship('SorteioParticipante', 
                                       foreign_keys='SorteioParticipante.added_by',
                                       backref='added_by_user', 
                                       lazy=True)
    loots_created = db.relationship('SorteioPremio', backref='creator', lazy=True)
    webhooks = db.relationship('WebhookConfig', backref='owner', cascade='all, delete-orphan', lazy=True)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)
    
    # Propriedades para Flask-Login
    @property
    def is_active_user(self):
        return self.is_active

    def get_id(self):
        return str(self.id)

    # Flask-Login attributes
    is_authenticated = True
    is_anonymous = False
    # is_active é um campo no banco, então o Flask-Login usará o valor do campo automaticamente.

class MarketplaceListing(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    seller_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    type = db.Column(db.String(20), nullable=False)  # sell, buy, trade
    name = db.Column(db.String(100), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    price = db.Column(db.Integer, default=0)
    trade_for = db.Column(db.String(200))
    quantity = db.Column(db.Integer, default=1)
    condition = db.Column(db.String(20), default='worn')
    description = db.Column(db.Text)
    discord_contact = db.Column(db.String(50))
    status = db.Column(db.String(20), default='active')  # active, completed, cancelled
    created_at = db.Column(db.DateTime, default=get_now)
    completed_at = db.Column(db.DateTime)
    
    def to_dict(self):
        return {
            'id': self.id,
            'seller': self.seller_user.username,
            'seller_discord': self.discord_contact,
            'type': self.type,
            'name': self.name,
            'category': self.category,
            'price': self.price,
            'trade_for': self.trade_for,
            'quantity': self.quantity,
            'condition': self.condition,
            'description': self.description,
            'status': self.status,
            'created_at': self.created_at.strftime('%d/%m/%Y %H:%M')
        }

class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    listing_id = db.Column(db.Integer, db.ForeignKey('marketplace_listing.id'))
    buyer_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    seller_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    item_name = db.Column(db.String(100))
    price = db.Column(db.Integer)
    quantity = db.Column(db.Integer)
    type = db.Column(db.String(20))
    timestamp = db.Column(db.DateTime, default=get_now)
    
    listing = db.relationship('MarketplaceListing', backref='transaction_record')

class SorteioParticipante(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    added_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(db.DateTime, default=get_now)
    is_active = db.Column(db.Boolean, default=True)

class SorteioPremio(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    icon = db.Column(db.String(10), default='📦')
    rarity = db.Column(db.String(20), default='common')
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(db.DateTime, default=get_now)
    is_active = db.Column(db.Boolean, default=True)
    times_won = db.Column(db.Integer, default=0)

class SorteioHistorico(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    winner_name = db.Column(db.String(100))
    winner_discord_id = db.Column(db.String(30), nullable=True)
    loot_name = db.Column(db.String(100))
    loot_icon = db.Column(db.String(10))
    loot_rarity = db.Column(db.String(20))
    timestamp = db.Column(db.DateTime, default=get_now)
    discord_sent = db.Column(db.Boolean, default=False)
    participants_count = db.Column(db.Integer)
    
    def to_dict(self):
        return {
            'id': self.id,
            'winner': self.winner_name,
            'loot': self.loot_name,
            'icon': self.loot_icon,
            'rarity': self.loot_rarity,
            'timestamp': self.timestamp.strftime('%d/%m/%Y %H:%M'),
            'discord_sent': self.discord_sent
        }

class WebhookConfig(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    type = db.Column(db.String(20))  # market, sorteio
    url = db.Column(db.String(500))
    username = db.Column(db.String(100))
    avatar_url = db.Column(db.String(500))
    notify_winner = db.Column(db.Boolean, default=True)
    ping_winner = db.Column(db.Boolean, default=True)
    show_loot = db.Column(db.Boolean, default=True)
    show_stats = db.Column(db.Boolean, default=True)
    is_active = db.Column(db.Boolean, default=True)
    last_test = db.Column(db.DateTime)

class ChatMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    content = db.Column(db.String(500), nullable=False)
    timestamp = db.Column(db.DateTime, default=get_now)
    
    user = db.relationship('User', backref=db.backref('messages', cascade='all, delete-orphan'))
    
    def to_dict(self):
        return {
            'id': self.id,
            'username': self.user.username,
            'content': self.content,
            'timestamp': self.timestamp.strftime('%H:%M'),
            'full_date': self.timestamp.strftime('%d/%m/%Y %H:%M')
        }

# ========== AUTHENTICATION ==========

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('Acesso restrito a administradores.', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

def staff_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or (not current_user.is_admin and not current_user.is_moderator):
            flash('Acesso restrito a membros da staff.', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

# ========== ROUTES ==========

@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        remember = bool(request.form.get('remember'))
        
        user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()
        
        if user and user.check_password(password):
            if not user.is_active:
                flash('Conta desativada. Contate um administrador.', 'error')
                return redirect(url_for('login'))
            
            user.last_login = get_now()
            db.session.commit()
            login_user(user, remember=remember, duration=timedelta(days=7))
            flash(f'Bem-vindo, {user.username}!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Usuário ou senha incorretos.', 'error')
    
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Você saiu do sistema.', 'info')
    return redirect(url_for('login'))

# ========== MAIN PAGES ==========

@app.route('/dashboard')
@login_required
def dashboard():
    # Estatísticas
    active_listings = db.session.execute(
        db.select(db.func.count(MarketplaceListing.id)).filter_by(status='active')
    ).scalar() or 0
    
    total_value = db.session.execute(
        db.select(db.func.sum(MarketplaceListing.price)).filter_by(status='active')
    ).scalar() or 0
    
    participants_count = db.session.execute(
        db.select(db.func.count(SorteioParticipante.id)).filter_by(is_active=True)
    ).scalar() or 0
    
    sorteios_count = db.session.execute(db.select(db.func.count(SorteioHistorico.id))).scalar() or 0
    
    # Transações de hoje
    today = get_now().replace(hour=0, minute=0, second=0, microsecond=0)
    today_trades = db.session.execute(
        db.select(db.func.count(Transaction.id)).filter(Transaction.timestamp >= today)
    ).scalar() or 0
    
    # Anúncios recentes
    recent_listings = db.session.execute(
        db.select(MarketplaceListing).filter_by(status='active').order_by(MarketplaceListing.created_at.desc()).limit(5)
    ).scalars().all()
    
    # Últimos ganhadores
    recent_winners = db.session.execute(
        db.select(SorteioHistorico).order_by(SorteioHistorico.timestamp.desc()).limit(5)
    ).scalars().all()
    
    return render_template('dashboard.html',
                         active_listings=active_listings,
                         total_value=total_value,
                         participants_count=participants_count,
                         sorteios_count=sorteios_count,
                         today_trades=today_trades,
                         recent_listings=recent_listings,
                         recent_winners=recent_winners)

@app.route('/marketplace')
@login_required
def marketplace():
    listings = db.session.execute(
        db.select(MarketplaceListing).filter_by(status='active').order_by(MarketplaceListing.created_at.desc())
    ).scalars().all()
    
    webhook = db.session.execute(
        db.select(WebhookConfig).filter_by(user_id=current_user.id, type='market')
    ).scalar_one_or_none()
    
    return render_template('marketplace.html', listings=listings, webhook=webhook)

@app.route('/sorteios')
@login_required
def sorteios():
    participants = db.session.execute(
        db.select(SorteioParticipante).filter_by(is_active=True)
    ).scalars().all()
    
    loots = db.session.execute(
        db.select(SorteioPremio).filter_by(is_active=True)
    ).scalars().all()
    
    history = db.session.execute(
        db.select(SorteioHistorico).order_by(SorteioHistorico.timestamp.desc()).limit(20)
    ).scalars().all()
    
    # Webhook config
    webhook = db.session.execute(
        db.select(WebhookConfig).filter_by(user_id=current_user.id, type='sorteio')
    ).scalar_one_or_none()
    
    return render_template('sorteios.html', 
                         participants=participants, 
                         loots=loots, 
                         history=history,
                         webhook=webhook)

@app.route('/settings')
@login_required
def settings():
    return render_template('settings.html')

@app.route('/admin')
@login_required
@staff_required
def admin():
    users = db.session.execute(db.select(User)).scalars().all()
    
    all_listings = db.session.execute(
        db.select(MarketplaceListing).order_by(MarketplaceListing.created_at.desc()).limit(50)
    ).scalars().all()
    
    todos_sorteios = db.session.execute(
        db.select(SorteioHistorico).order_by(SorteioHistorico.timestamp.desc()).limit(50)
    ).scalars().all()
    
    return render_template('admin.html', users=users, listings=all_listings, sorteios=todos_sorteios, now=get_now())

@app.route('/api/admin/create_user', methods=['POST'])
@login_required
@staff_required
def admin_create_user():
    try:
        data = request.get_json()
        username = data.get('username')
        password = data.get('password')
        discord_id = data.get('discord_id', '').strip()
        is_admin = data.get('is_admin', False)
        is_moderator = data.get('is_moderator', False)
        
        # Apenas admins podem criar outros admins ou moderadores
        if not current_user.is_admin:
            is_admin = False
            is_moderator = False
        
        print(f"Tentativa de criar usuário: {username}")
        
        if not username:
            return jsonify({'error': 'Nome de usuário é obrigatório'}), 400
        if not password:
            return jsonify({'error': 'Senha é obrigatória'}), 400
        if not discord_id:
            return jsonify({'error': 'Discord ID é obrigatório para o sistema de notificações'}), 400
        
        # Verificar se o usuário já existe
        existing_user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()
        if existing_user:
            print(f"DEBUG: Falha - usuário '{username}' já existe")
            return jsonify({'error': 'Nome de usuário já existe'}), 400
        
        user = User(username=username, is_admin=is_admin, is_moderator=is_moderator)
        user.set_password(password)
        
        user.discord_id = discord_id
        user.is_discord_verified = True
            
        db.session.add(user)
        db.session.commit()
        
        print(f"DEBUG: Usuário '{username}' criado com sucesso!")
        return jsonify({'success': True, 'message': f'Usuário {username} criado com sucesso!'})
    except Exception as e:
        db.session.rollback()
        print(f"DEBUG ERROR: Erro na criação de usuário: {str(e)}")
        return jsonify({'error': f'Erro interno: {str(e)}'}), 500

@app.route('/api/admin/delete_user/<int:user_id>', methods=['DELETE'])
@login_required
@admin_required
def admin_delete_user(user_id):
    if current_user.id == user_id:
        return jsonify({'error': 'Você não pode excluir sua própria conta'}), 400
        
    user = db.get_or_404(User, user_id)
    username = user.username
    
    try:
        # Remover referências em SorteioParticipante onde o usuário foi quem adicionou (added_by)
        db.session.execute(
            db.update(SorteioParticipante).where(SorteioParticipante.added_by == user_id).values(added_by=None)
        )
        
        # Remover referências em SorteioPremio onde o usuário foi quem criou
        db.session.execute(
            db.update(SorteioPremio).where(SorteioPremio.created_by == user_id).values(created_by=None)
        )
        
        db.session.delete(user)
        db.session.commit()
        return jsonify({'success': True, 'message': f'Usuário {username} removido com sucesso!'})
    except Exception as e:
        db.session.rollback()
        print(f"Erro ao excluir usuário: {e}")
        return jsonify({'error': 'Não foi possível excluir o usuário devido a registros vinculados. Tente desativar a conta em vez de excluir.'}), 500

@app.route('/api/admin/toggle_user_status/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_toggle_user_status(user_id):
    if current_user.id == user_id:
        return jsonify({'error': 'Você não pode desativar sua própria conta'}), 400
        
    user = db.get_or_404(User, user_id)
    user.is_active = not user.is_active
    db.session.commit()
    
    status = "ativada" if user.is_active else "desativada"
    return jsonify({'success': True, 'message': f'Conta de {user.username} {status} com sucesso!'})

@app.route('/api/admin/edit_user/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_edit_user(user_id):
    data = request.get_json()
    user = db.get_or_404(User, user_id)
    
    new_username = data.get('username', '').strip()
    new_discord_id = data.get('discord_id', '').strip()
    new_password = data.get('password', '').strip()
    is_admin = data.get('is_admin', user.is_admin)
    is_moderator = data.get('is_moderator', user.is_moderator)
    
    if not new_username:
        return jsonify({'error': 'Nome de usuário é obrigatório'}), 400
        
    # Verificar unicidade se mudou
    if new_username != user.username:
        if db.session.execute(db.select(User).filter_by(username=new_username)).scalar_one_or_none():
            return jsonify({'error': 'Nome de usuário já existe'}), 400

    user.username = new_username
    user.discord_id = new_discord_id
    user.is_admin = is_admin
    user.is_moderator = is_moderator
    
    if new_password:
        if len(new_password) < 6:
            return jsonify({'error': 'A senha deve ter pelo menos 6 caracteres'}), 400
        user.set_password(new_password)
        
    db.session.commit()
    return jsonify({'success': True, 'message': f'Dados de {user.username} atualizados!'})

@app.route('/api/user/verify_discord', methods=['POST'])
@login_required
def verify_discord():
    data = request.get_json()
    discord_username = data.get('discord_username')
    discord_id = data.get('discord_id')
    
    if not discord_username:
        return jsonify({'error': 'Nome de usuário do Discord é obrigatório'}), 400
    
    current_user.discord_username = discord_username
    if discord_id:
        current_user.discord_id = discord_id
    current_user.is_discord_verified = True
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Discord vinculado com sucesso!'})

@app.route('/api/user/settings', methods=['POST'])
@login_required
def update_settings():
    data = request.get_json()
    new_username = data.get('username', '').strip()
    new_discord_id = data.get('discord_id', '').strip()
    new_password = data.get('password', '').strip()
    
    # Validar campos básicos
    if not new_username:
        return jsonify({'error': 'Nome de usuário é obrigatório'}), 400
        
    # Verificar se o novo username já existe (e não é o atual)
    if new_username != current_user.username:
        existing_user = db.session.execute(db.select(User).filter_by(username=new_username)).scalar_one_or_none()
        if existing_user:
            return jsonify({'error': 'Este nome de usuário já está em uso'}), 400

    # Atualizar dados
    current_user.username = new_username
    current_user.discord_id = new_discord_id
    
    if new_password:
        if len(new_password) < 6:
            return jsonify({'error': 'A nova senha deve ter pelo menos 6 caracteres'}), 400
        current_user.set_password(new_password)
        
    db.session.commit()
    return jsonify({'success': True, 'message': 'Configurações atualizadas com sucesso!'})

# ========== API ENDPOINTS ==========

@app.route('/api/marketplace/listing', methods=['POST'])
@login_required
def create_listing():
    if not current_user.is_discord_verified:
        return jsonify({'error': 'Você precisa vincular seu Discord antes de realizar transações.'}), 403
        
    data = request.get_json()
    
    listing = MarketplaceListing(
        seller_id=current_user.id,
        type=data.get('type', 'sell'),
        name=data.get('name'),
        category=data.get('category', 'other'),
        price=int(data.get('price', 0)),
        trade_for=data.get('trade_for'),
        quantity=int(data.get('quantity', 1)),
        condition=data.get('condition', 'worn'),
        description=data.get('description'),
        discord_contact=data.get('discord_contact')
    )
    
    db.session.add(listing)
    db.session.commit()
    
    # Enviar para Discord usando o Webhook Fixo do Mercado
    market_webhook_obj = WebhookConfig(
        url=FIXED_MARKET_WEBHOOK,
        username='MARKETPLACE $!A',
        is_active=True
    )
    send_discord_webhook(market_webhook_obj, listing)
    
    return jsonify({'success': True, 'listing': listing.to_dict()})

@app.route('/api/marketplace/listing/<int:id>/complete', methods=['POST'])
@login_required
def complete_listing(id):
    if not current_user.is_discord_verified:
        return jsonify({'error': 'Você precisa vincular seu Discord antes de realizar transações.', 'needs_discord': True}), 403
        
    listing = db.get_or_404(MarketplaceListing, id)
    
    if listing.status != 'active':
        return jsonify({'error': 'Anúncio não está ativo'}), 400
    
    if listing.seller_id == current_user.id:
        return jsonify({'error': 'Você não pode comprar seu próprio item'}), 400
    
    # Criar transação
    transaction = Transaction(
        listing_id=listing.id,
        buyer_id=current_user.id,
        seller_id=listing.seller_id,
        item_name=listing.name,
        price=listing.price,
        quantity=listing.quantity,
        type=listing.type
    )
    
    listing.status = 'completed'
    listing.completed_at = get_now()
    
    db.session.add(transaction)
    db.session.commit()
    
    # Notificar no Discord usando o Webhook Fixo do Mercado
    market_webhook_obj = WebhookConfig(
        url=FIXED_MARKET_WEBHOOK,
        username='MARKETPLACE $!A',
        is_active=True
    )
    send_purchase_webhook(market_webhook_obj, listing, current_user)
    
    return jsonify({'success': True})

@app.route('/api/marketplace/listing/<int:id>/contact', methods=['POST'])
@login_required
def contact_listing(id):
    if not current_user.is_discord_verified:
        return jsonify({'error': 'Você precisa vincular seu Discord antes de entrar em contato.', 'needs_discord': True}), 403
        
    listing = db.get_or_404(MarketplaceListing, id)
    
    if listing.seller_id == current_user.id:
        return jsonify({'error': 'Você não pode entrar em contato com seu próprio anúncio'}), 400

    # Notificar no Discord usando o Webhook Fixo do Mercado
    market_webhook_obj = WebhookConfig(
        url=FIXED_MARKET_WEBHOOK,
        username='MARKETPLACE $!A',
        is_active=True
    )
    send_contact_webhook(market_webhook_obj, listing, current_user)
    
    return jsonify({'success': True, 'message': 'Solicitação de contato enviada ao Discord do vendedor!'})

@app.route('/api/marketplace/listings')
@login_required
def get_listings():
    type_filter = request.args.get('type', 'all')
    category_filter = request.args.get('category', 'all')
    
    stmt = db.select(MarketplaceListing).filter_by(status='active')
    
    if type_filter != 'all':
        stmt = stmt.filter_by(type=type_filter)
    if category_filter != 'all':
        stmt = stmt.filter_by(category=category_filter)
    
    stmt = stmt.order_by(MarketplaceListing.created_at.desc())
    listings = db.session.execute(stmt).scalars().all()
    return jsonify([l.to_dict() for l in listings])

# ========== MARKET CHAT API ==========

@app.route('/api/chat/messages')
@login_required
def get_chat_messages():
    # Pegar as últimas 50 mensagens
    stmt = db.select(ChatMessage).order_by(ChatMessage.timestamp.desc()).limit(50)
    messages = db.session.execute(stmt).scalars().all()
    # Inverter para mostrar em ordem cronológica
    return jsonify([m.to_dict() for m in reversed(messages)])

@app.route('/api/chat/send', methods=['POST'])
@login_required
def send_chat_message():
    data = request.get_json()
    content = data.get('content', '').strip()
    
    if not content:
        return jsonify({'error': 'Mensagem vazia'}), 400
    
    if len(content) > 500:
        return jsonify({'error': 'Mensagem muito longa (máx 500 caracteres)'}), 400
    
    message = ChatMessage(
        user_id=current_user.id,
        content=content
    )
    db.session.add(message)
    db.session.commit()
    
    return jsonify({'success': True, 'message': message.to_dict()})

# ========== SORTEIO SYSTEM API ==========

@app.route('/api/sorteio/participante', methods=['POST'])
@login_required
def add_participant():
    data = request.get_json()
    names = data.get('names', [])
    
    added = []
    for name in names:
        if name.strip():
            participant = SorteioParticipante(
                name=name.strip(),
                added_by=current_user.id
            )
            db.session.add(participant)
            added.append(name.strip())
    
    db.session.commit()
    return jsonify({'success': True, 'added': added, 'count': len(added)})

@app.route('/api/sorteio/participante/<int:id>', methods=['DELETE'])
@login_required
def remove_participant(id):
    participant = db.get_or_404(SorteioParticipante, id)
    participant.is_active = False
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/sorteio/participantes/limpar', methods=['POST'])
@login_required
def clear_participants():
    db.session.execute(
        db.update(SorteioParticipante).values(is_active=False)
    )
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/sorteio/premio', methods=['POST'])
@login_required
def add_loot():
    data = request.get_json()
    
    loot = SorteioPremio(
        name=data.get('name'),
        icon=data.get('icon', '📦'),
        rarity=data.get('rarity', 'common'),
        created_by=current_user.id
    )
    db.session.add(loot)
    db.session.commit()
    
    return jsonify({'success': True, 'id': loot.id})

@app.route('/api/sorteio/premio/<int:id>', methods=['DELETE'])
@login_required
def remove_loot(id):
    loot = db.get_or_404(SorteioPremio, id)
    loot.is_active = False
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/sorteio/executar', methods=['POST'])
@login_required
@staff_required
def executar_sorteio():
    # Limpeza automática: remover sorteios com mais de 24 horas
    try:
        cutoff = get_now() - timedelta(hours=24)
        db.session.execute(db.delete(SorteioHistorico).where(SorteioHistorico.timestamp < cutoff))
        db.session.commit()
    except Exception as e:
        print(f"Erro na limpeza automática de 24h: {e}")
        db.session.rollback()

    data = request.get_json()
    auto_remove = data.get('auto_remove', True)
    
    # Buscar participantes ativos
    participants = SorteioParticipante.query.filter_by(is_active=True).all()
    loots = SorteioPremio.query.filter_by(is_active=True).all()
    
    if not participants:
        return jsonify({'error': 'Nenhum participante ativo'}), 400
    if not loots:
        return jsonify({'error': 'Nenhum loot disponível'}), 400
    
    # Sortear
    import random
    winner = random.choice(participants)
    
    # Verificar se o ganhador está sob restrição de lendários
    winner_is_restricted = False
    
    # 1. Verificar no objeto participante (se houver campo) ou se for um User
    if winner.user_id:
        winner_user = db.session.get(User, winner.user_id)
        if winner_user and winner_user.restricted_from_legendary:
            winner_is_restricted = True
    else:
        # Se não for um User registrado, verificar no histórico pelo nome
        last_win = db.session.execute(
            db.select(SorteioHistorico)
            .filter_by(winner_name=winner.name)
            .order_by(SorteioHistorico.timestamp.desc())
        ).scalars().first()
        
        if last_win and last_win.loot_rarity.lower() in ['legendary', 'lendário', 'lendario']:
            winner_is_restricted = True
    
    # Se estiver sob restrição, filtrar loots lendários
    available_loots = loots
    if winner_is_restricted:
        # Filtrar para remover itens com raridade 'legendary' (ou 'lendário')
        available_loots = [l for l in loots if l.rarity.lower() not in ['legendary', 'lendário', 'lendario']]
        
        # Caso só existam itens lendários (o que não deve acontecer se houver variedade), 
        # permitimos o lendário mas o sistema deve ter variedade.
        if not available_loots:
            available_loots = loots
            
    loot = random.choice(available_loots)
    
    # Obter Discord ID se disponível
    winner_discord_id = None
    if winner.user_id:
        winner_user = db.session.get(User, winner.user_id)
        if winner_user:
            winner_discord_id = winner_user.discord_id
            
            # Atualizar status de restrição para o PRÓXIMO sorteio
            if loot.rarity.lower() in ['legendary', 'lendário', 'lendario']:
                winner_user.restricted_from_legendary = True
            else:
                # Se ganhou algo não lendário, limpa a restrição para poder ganhar lendário de novo
                winner_user.restricted_from_legendary = False
    
    # Registrar no histórico
    history = SorteioHistorico(
        winner_name=winner.name,
        winner_discord_id=winner_discord_id,
        loot_name=loot.name,
        loot_icon=loot.icon,
        loot_rarity=loot.rarity,
        participants_count=len(participants)
    )
    db.session.add(history)
    
    # Atualizar contador do loot
    loot.times_won += 1
    
    # Remover loot sorteado para que não possa ser ganho novamente
    loot.is_active = False
    
    # Remover se configurado
    if auto_remove:
        winner.is_active = False
    
    db.session.commit()
    
    # Enviar para Discord (Priorizar Webhook Fixo)
    discord_sent = False
    
    # Criar um objeto WebhookConfig temporário para a função de envio se o fixo existir
    fixed_webhook_obj = WebhookConfig(
        url=FIXED_SORTEIO_WEBHOOK,
        username='SORTEADOR $!A',
        ping_winner=True,
        notify_winner=True,
        is_active=True
    )
    
    discord_sent = send_sorteio_webhook(fixed_webhook_obj, history, len(participants) - (1 if auto_remove else 0))
    
    if discord_sent:
        history.discord_sent = True
        db.session.commit()
    else:
        # Tenta o webhook configurado pelo usuário se o fixo falhar ou não for o desejado
        webhook = db.session.execute(
            db.select(WebhookConfig).filter_by(user_id=current_user.id, type='sorteio')
        ).scalar_one_or_none()
        
        if webhook and webhook.is_active and webhook.notify_winner:
            discord_sent = send_sorteio_webhook(webhook, history, len(participants) - (1 if auto_remove else 0))
            if discord_sent:
                history.discord_sent = True
                db.session.commit()
    
    return jsonify({
        'success': True,
        'winner': winner.name,
        'loot': {'name': loot.name, 'icon': loot.icon, 'rarity': loot.rarity},
        'removed': auto_remove,
        'discord_sent': discord_sent
    })

@app.route('/api/sorteio/historico/limpar', methods=['POST'])
@login_required
@staff_required
def clear_sorteio_historico():
    try:
        db.session.execute(db.delete(SorteioHistorico))
        db.session.commit()
        return jsonify({'success': True, 'message': 'Histórico de sorteios removido!'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': f'Erro ao limpar histórico: {str(e)}'}), 500

@app.route('/api/ingest/register', methods=['POST'])
def ingest_register():
    # Verificar Token de Autenticação para segurança
    token = request.headers.get('Authorization')
    if token != f"Bearer {API_AUTH_TOKEN}":
        return jsonify({'error': 'Não autorizado'}), 401
        
    try:
        data = request.get_json()
        # Formato esperado:
        # { "username": "...", "password": "...", "discord_id": "...", "discord_username": "..." }
        
        username = data.get('username')
        password = data.get('password')
        discord_id = data.get('discord_id')
        discord_username = data.get('discord_username')
        
        if not username or not password or not discord_id:
            return jsonify({'error': 'Dados incompletos'}), 400
            
        # Verificar se o usuário já existe
        existing_user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()
        if existing_user:
            return jsonify({'error': 'Nome de usuário já existe'}), 400
            
        # Verificar se o Discord ID já está em uso
        existing_discord = db.session.execute(db.select(User).filter_by(discord_id=str(discord_id))).scalar_one_or_none()
        if existing_discord:
            return jsonify({'error': 'Este Discord já está vinculado a outra conta'}), 400
            
        user = User(
            username=username,
            discord_id=str(discord_id),
            discord_username=discord_username,
            is_discord_verified=True
        )
        user.set_password(password)
        
        db.session.add(user)
        db.session.commit()
        
        # Notificar no Discord via Webhook Fixo de Registro
        send_register_notification(user)
        
        return jsonify({'success': True, 'message': f'Usuário {username} registrado com sucesso!'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# ========== WEBHOOK MANAGEMENT ==========

@app.route('/api/webhook', methods=['POST'])
@login_required
def save_webhook():
    data = request.get_json()
    
    webhook = db.session.execute(
        db.select(WebhookConfig).filter_by(user_id=current_user.id, type=data.get('type'))
    ).scalar_one_or_none()
    
    if webhook:
        webhook.url = data.get('url')
        webhook.username = data.get('username')
        webhook.avatar_url = data.get('avatar_url')
        webhook.notify_winner = data.get('notify_winner', True)
        webhook.ping_winner = data.get('ping_winner', True)
        webhook.show_loot = data.get('show_loot', True)
        webhook.show_stats = data.get('show_stats', True)
    else:
        webhook = WebhookConfig(
            user_id=current_user.id,
            type=data.get('type'),
            url=data.get('url'),
            username=data.get('username'),
            avatar_url=data.get('avatar_url'),
            notify_winner=data.get('notify_winner', True),
            ping_winner=data.get('ping_winner', True),
            show_loot=data.get('show_loot', True),
            show_stats=data.get('show_stats', True)
        )
        db.session.add(webhook)
    
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/webhook/test', methods=['POST'])
@login_required
def test_webhook():
    data = request.get_json()
    url = data.get('url')
    type = data.get('type')
    
    try:
        payload = {
            'content': f'🔌 **Teste de Conexão - $!A CLAN**\nWebhook configurado com sucesso! ✅\nTipo: {type.upper()}',
            'username': data.get('username') or 'SORTEADOR'
        }
        
        if data.get('avatar_url'):
            payload['avatar_url'] = data.get('avatar_url')
        
        response = requests.post(url, json=payload, timeout=5)
        
        if response.status_code in [200, 204]:
            # Atualizar status no banco
            webhook = db.session.execute(
                db.select(WebhookConfig).filter_by(user_id=current_user.id, type=type)
            ).scalar_one_or_none()
            if webhook:
                webhook.last_test = get_now()
                webhook.is_active = True
                db.session.commit()
            return jsonify({'success': True})
        else:
            return jsonify({'error': f'HTTP {response.status_code}'}), 400
            
    except Exception as e:
        return jsonify({'error': str(e)}), 400

# ========== DISCORD WEBHOOK HELPERS ==========

def send_discord_webhook(webhook, listing):
    try:
        type_emoji = {'sell': '🔴', 'buy': '🟢', 'trade': '🔵'}
        type_label = {'sell': 'VENDENDO', 'buy': 'COMPRANDO', 'trade': 'TROCANDO'}
        
        embed = {
            'title': f"{type_emoji.get(listing.type, '📦')} {type_label.get(listing.type, 'ANÚNCIO')} - {listing.name}",
            'color': 0xff6b35 if listing.type == 'sell' else 0x27ae60 if listing.type == 'buy' else 0x3498db,
            'fields': [
                {'name': '👤 Vendedor', 'value': listing.seller_user.username, 'inline': True},
                {'name': '💰 Preço', 'value': f"{listing.price} moedas", 'inline': True},
                {'name': '📦 Quantidade', 'value': str(listing.quantity), 'inline': True}
            ],
            'timestamp': listing.created_at.isoformat()
        }
        
        payload = {
            'username': webhook.username or 'DayZ Marketplace',
            'embeds': [embed]
        }
        
        if webhook.avatar_url:
            payload['avatar_url'] = webhook.avatar_url
            
        requests.post(webhook.url, json=payload, timeout=5)
        
    except Exception as e:
        print(f"Erro ao enviar webhook: {e}")

def send_purchase_webhook(webhook, listing, buyer):
    try:
        seller_mention = f"<@{listing.seller_user.discord_id}>" if listing.seller_user.discord_id else listing.seller_user.username
        buyer_mention = f"<@{buyer.discord_id}>" if buyer.discord_id else buyer.discord_username
        
        embed = {
            'title': f"🤝 NEGÓCIO FECHADO! - {listing.name}",
            'color': 0xf1c40f, # Gold/Yellow
            'description': f"Um sobrevivente está interessado no seu anúncio!",
            'fields': [
                {'name': '📦 Item', 'value': listing.name, 'inline': True},
                {'name': '💰 Valor', 'value': f"{listing.price} moedas" if listing.type != 'trade' else f"Troca por: {listing.trade_for}", 'inline': True},
                {'name': '👤 Vendedor', 'value': listing.seller_user.username, 'inline': False},
                {'name': '🛒 Comprador', 'value': buyer.username, 'inline': True},
                {'name': '🎮 Discord do Comprador', 'value': buyer_mention, 'inline': True}
            ],
            'footer': {'text': 'Entre em contato pelo Discord para finalizar a entrega!'},
            'timestamp': get_now().isoformat()
        }
        
        payload = {
            'username': webhook.username or 'Marketplace $!A',
            'content': f"🔔 **Notificação para {seller_mention}**",
            'embeds': [embed]
        }
        
        if webhook.avatar_url:
            payload['avatar_url'] = webhook.avatar_url
            
        requests.post(webhook.url, json=payload, timeout=5)
        
    except Exception as e:
        print(f"Erro ao enviar webhook de compra: {e}")

def send_contact_webhook(webhook, listing, buyer):
    try:
        seller_mention = f"<@{listing.seller_user.discord_id}>" if listing.seller_user.discord_id else listing.seller_user.username
        buyer_mention = f"<@{buyer.discord_id}>" if buyer.discord_id else buyer.discord_username

        embed = {
            'title': f"📞 PEDIDO DE CONTATO! - {listing.name}",
            'color': 0x3498db, # Blue
            'description': f"Um sobrevivente quer conversar sobre seu anúncio!",
            'fields': [
                {'name': '📦 Item', 'value': listing.name, 'inline': True},
                {'name': '👤 Vendedor', 'value': listing.seller_user.username, 'inline': True},
                {'name': '🛒 Interessado', 'value': buyer.username, 'inline': True},
                {'name': '🎮 Discord para Contato', 'value': buyer_mention, 'inline': True}
            ],
            'footer': {'text': 'Adicione no Discord para conversar!'},
            'timestamp': get_now().isoformat()
        }
        
        payload = {
            'username': webhook.username or 'Marketplace $!A',
            'content': f"🔔 **Ei {seller_mention}! Alguém quer falar com você.**",
            'embeds': [embed]
        }
        
        if webhook.avatar_url:
            payload['avatar_url'] = webhook.avatar_url
            
        requests.post(webhook.url, json=payload, timeout=5)
        
    except Exception as e:
        print(f"Erro ao enviar webhook de contato: {e}")

def send_sorteio_webhook(webhook, history, remaining):
    try:
        # Menção do ganhador se tiver Discord ID
        winner_mention = f"<@{history.winner_discord_id}>" if history.winner_discord_id else history.winner_name
        
        embed = {
            'title': f"� TEMOS UM GANHADOR! - {history.loot_name}",
            'color': 0xe74c3c, # Vermelho DayZ
            'thumbnail': {'url': 'https://i.imgur.com/8QpX7qV.png'}, # Pode ser um ícone de loot
            'fields': [
                {'name': '🏆 Ganhador', 'value': winner_mention, 'inline': True},
                {'name': '🎁 Prêmio', 'value': f"{history.loot_icon} {history.loot_name}", 'inline': True},
                {'name': '� Raridade', 'value': history.loot_rarity.upper(), 'inline': True}
            ],
            'footer': {'text': f'Sorteio realizado em {history.timestamp.strftime("%d/%m/%Y %H:%M")} | Restam {remaining} participantes'},
            'timestamp': history.timestamp.isoformat()
        }
        
        if webhook.show_stats:
            embed['fields'].append({'name': '📊 Estatísticas', 'value': f'Total de participantes: {history.participants_count}', 'inline': False})

        payload = {
            'username': webhook.username or 'SORTEADOR $!A',
            'content': f"🎊 Parabéns {winner_mention}! Você ganhou o sorteio! 🎊" if webhook.ping_winner else "🎉 Novo sorteio realizado! 🎉",
            'embeds': [embed]
        }
        
        if webhook.avatar_url:
            payload['avatar_url'] = webhook.avatar_url
            
        response = requests.post(webhook.url, json=payload, timeout=5)
        return response.status_code in [200, 204]
        
    except Exception as e:
        print(f"Erro ao enviar webhook de sorteio: {e}")
        return False

def send_register_notification(user):
    try:
        user_mention = f"<@{user.discord_id}>"
        
        embed = {
            'title': "✅ NOVO REGISTRO NO SITE!",
            'color': 0x27ae60, # Green
            'thumbnail': {'url': 'https://i.imgur.com/8QpX7qV.png'},
            'fields': [
                {'name': '👤 Usuário', 'value': user.username, 'inline': True},
                {'name': '🎮 Discord', 'value': user_mention, 'inline': True},
                {'name': '📅 Data', 'value': user.created_at.strftime('%d/%m/%Y %H:%M'), 'inline': False}
            ],
            'footer': {'text': 'SIA SYSTEM - Registro via Discord'},
            'timestamp': user.created_at.isoformat()
        }
        
        payload = {
            'username': 'SIA REGISTRY',
            'content': f"🎉 Bem-vindo ao clã, **{user.username}**!",
            'embeds': [embed]
        }
        
        requests.post(FIXED_REGISTRY_WEBHOOK, json=payload, timeout=5)
        return True
    except Exception as e:
        print(f"Erro ao enviar notificação de registro: {e}")
        return False

# ========== ERROR HANDLERS ==========

@app.errorhandler(404)
def page_not_found(e):
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.errorhandler(500)
def internal_server_error(e):
    return "Erro Interno no Servidor. Tente novamente mais tarde.", 500

# ========== INITIALIZATION ==========

def init_db():
    with app.app_context():
        db.create_all()
        
        # Criar admin padrão se não existir
        admin_username = 'thesuspect'
        
        # Verificar por username
        admin = db.session.execute(
            db.select(User).filter_by(username=admin_username)
        ).scalar_one_or_none()
        
        if not admin:
            admin = User(
                username=admin_username,
                is_admin=True
            )
            admin.set_password('11012024')
            db.session.add(admin)
            db.session.commit()
            print(f"DEBUG: Administrador '{admin_username}' criado.")
        else:
            # Garantir que o usuário encontrado seja admin
            if not admin.is_admin:
                admin.is_admin = True
                db.session.commit()
                print(f"Privilégios de admin concedidos a: {admin.username}")

# Inicializar banco de dados ao carregar o módulo
with app.app_context():
    init_db()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    # Em produção, debug deve ser False. Ativado apenas se explicitamente definido.
    is_debug = os.environ.get('FLASK_DEBUG', 'True').lower() == 'true'
    app.run(host='0.0.0.0', port=port, debug=is_debug)