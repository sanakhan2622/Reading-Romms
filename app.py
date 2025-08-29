import json
import math
import requests
from flask import Flask, request, jsonify, render_template
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from datetime import datetime, timedelta

# --- App and Database Configuration ---
app = Flask(__name__)
# Updated database name from 'librivault.db' to 'readingroom.db'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///readingroom.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = 'a_very_secret_key' # You should change this to a random value

db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)

# --- Database Models ---

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(128), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    borrows = db.relationship('Borrow', backref='borrower', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Book(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    author = db.Column(db.String(120), nullable=False)
    genre = db.Column(db.String(80), nullable=False)
    publication_year = db.Column(db.Integer)
    is_available = db.Column(db.Boolean, default=True)

class Borrow(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    book_id = db.Column(db.Integer, db.ForeignKey('book.id'), nullable=False)
    borrow_date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    due_date = db.Column(db.Date, nullable=False)
    return_date = db.Column(db.Date, nullable=True)

# --- User Loader for Flask-Login ---
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- Routes ---

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['POST'])
def register():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    if not username or not password:
        return jsonify({"error": "Username and password are required"}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({"error": "Username already exists"}), 409
    
    is_admin_user = (User.query.count() == 0)
    
    new_user = User(username=username, is_admin=is_admin_user)
    new_user.set_password(password)
    db.session.add(new_user)
    db.session.commit()
    return jsonify({"message": "User registered successfully"}), 201

@app.route('/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    user = User.query.filter_by(username=username).first()
    if user and user.check_password(password):
        login_user(user)
        return jsonify({"message": "Logged in successfully", "is_admin": user.is_admin}), 200
    else:
        return jsonify({"error": "Invalid username or password"}), 401

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return jsonify({"message": "Logged out successfully"}), 200

@app.route('/check_login')
def check_login():
    return jsonify({'is_authenticated': current_user.is_authenticated, 'is_admin': current_user.is_authenticated and current_user.is_admin})

@app.route('/api/book/details', methods=['GET'])
def get_book_details():
    isbn = request.args.get('isbn')
    if not isbn:
        return jsonify({"error": "ISBN is required"}), 400

    try:
        response = requests.get(f"https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data")
        response.raise_for_status()
        data = response.json()
        
        book_data = data.get(f"ISBN:{isbn}", {})
        if not book_data:
            return jsonify({"error": "Book not found for this ISBN"}), 404
        
        authors = [author.get('name') for author in book_data.get('authors', [])]
        publication_year = book_data.get('publish_date')
        
        details = {
            "title": book_data.get('title', 'N/A'),
            "authors": ", ".join(authors) if authors else 'N/A',
            "publication_year": publication_year,
            "genres": [subject.get('name') for subject in book_data.get('subjects', [])]
        }
        return jsonify(details)
    except requests.exceptions.RequestException as e:
        return jsonify({"error": f"Failed to fetch data: {e}"}), 500

@app.route('/api/admin/reports', methods=['GET'])
@login_required
def get_admin_reports():
    if not current_user.is_admin:
        return jsonify({"error": "Unauthorized access"}), 403

    total_books = Book.query.count()
    total_users = User.query.count()
    currently_borrowed = Borrow.query.filter_by(return_date=None).count()
    overdue_books = Borrow.query.filter(Borrow.return_date == None, Borrow.due_date < datetime.utcnow().date()).count()

    most_borrowed_books = db.session.query(
        Book.title,
        Book.author,
        db.func.count(Borrow.book_id).label('borrow_count')
    ).join(Borrow).group_by(Book.id).order_by(db.func.count(Borrow.book_id).desc()).limit(5).all()

    popular_genres = db.session.query(
        Book.genre,
        db.func.count(Book.genre).label('book_count')
    ).group_by(Book.genre).order_by(db.func.count(Book.genre).desc()).limit(5).all()

    return jsonify({
        'total_books': total_books,
        'total_users': total_users,
        'currently_borrowed': currently_borrowed,
        'overdue_books': overdue_books,
        'most_borrowed_books': [{'title': b.title, 'author': b.author, 'borrow_count': b.borrow_count} for b in most_borrowed_books],
        'popular_genres': [{'genre': g.genre, 'book_count': g.book_count} for g in popular_genres]
    })

@app.route('/api/admin/users', methods=['GET'])
@login_required
def get_all_users():
    if not current_user.is_admin:
        return jsonify({"error": "Unauthorized access"}), 403
    
    users = User.query.all()
    user_list = [{'id': u.id, 'username': u.username, 'is_admin': u.is_admin} for u in users]
    return jsonify(user_list)

@app.route('/api/admin/users/<int:user_id>/toggle_admin', methods=['PUT'])
@login_required
def toggle_admin(user_id):
    if not current_user.is_admin:
        return jsonify({"error": "Unauthorized access"}), 403
    
    user = User.query.get(user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404
        
    user.is_admin = not user.is_admin
    db.session.commit()
    return jsonify({"message": f"Admin status for {user.username} toggled to {user.is_admin}"})

# --- Book Management API ---

@app.route('/api/books', methods=['GET', 'POST'])
def handle_books():
    if request.method == 'POST':
        if not current_user.is_admin:
            return jsonify({"error": "Unauthorized access"}), 403
        
        data = request.json
        new_book = Book(
            title=data['title'],
            author=data['author'],
            genre=data['genre'],
            publication_year=data.get('publication_year')
        )
        db.session.add(new_book)
        db.session.commit()
        return jsonify({"message": "Book added successfully!"}), 201
    
    if request.method == 'GET':
        page = request.args.get('page', 1, type=int)
        per_page = 10
        q = request.args.get('q', '')
        genre = request.args.get('genre', '')
        
        query = Book.query.order_by(Book.id.desc())
        
        if q:
            query = query.filter(db.or_(
                Book.title.contains(q),
                Book.author.contains(q)
            ))
        if genre:
            query = query.filter_by(genre=genre)

        paginated_books = query.paginate(page=page, per_page=per_page, error_out=False)

        books = [{'id': b.id, 'title': b.title, 'author': b.author, 'genre': b.genre, 'publication_year': b.publication_year, 'is_available': b.is_available} for b in paginated_books.items]
        
        return jsonify({
            'books': books,
            'total_pages': paginated_books.pages,
            'current_page': paginated_books.page,
            'total_books': paginated_books.total
        })

@app.route('/api/books/<int:book_id>', methods=['DELETE'])
@login_required
def delete_book(book_id):
    if not current_user.is_admin:
        return jsonify({"error": "Unauthorized access"}), 403

    book = Book.query.get_or_404(book_id)
    if not book.is_available:
        return jsonify({"error": "Cannot delete a book that is currently borrowed"}), 400

    db.session.delete(book)
    db.session.commit()
    return jsonify({"message": "Book deleted successfully"}), 200

# --- User Book Borrowing and Returning ---

@app.route('/api/books/<int:book_id>/borrow', methods=['POST'])
@login_required
def borrow_book(book_id):
    book = Book.query.get_or_404(book_id)
    
    if not book.is_available:
        return jsonify({"error": "Book is not available"}), 400

    # Define a due date (e.g., 14 days from now)
    due_date = datetime.utcnow().date() + timedelta(days=14)

    new_borrow = Borrow(user_id=current_user.id, book_id=book.id, due_date=due_date)
    book.is_available = False
    
    db.session.add(new_borrow)
    db.session.commit()
    return jsonify({"message": "Book borrowed successfully!"}), 200

@app.route('/api/my_books', methods=['GET'])
@login_required
def get_my_books():
    borrows = Borrow.query.filter_by(user_id=current_user.id, return_date=None).all()
    
    my_books = []
    for borrow in borrows:
        book = Book.query.get(borrow.book_id)
        is_overdue = borrow.due_date < datetime.utcnow().date()
        my_books.append({
            'id': book.id,
            'title': book.title,
            'author': book.author,
            'due_date': borrow.due_date.isoformat(),
            'is_overdue': is_overdue
        })
    return jsonify(my_books)

@app.route('/api/books/<int:book_id>/return', methods=['PUT'])
@login_required
def return_book(book_id):
    borrow = Borrow.query.filter_by(user_id=current_user.id, book_id=book_id, return_date=None).first()
    
    if not borrow:
        return jsonify({"error": "Book is not currently borrowed by this user"}), 404
        
    book = Book.query.get_or_404(book_id)
    book.is_available = True
    borrow.return_date = datetime.utcnow().date()
    
    db.session.commit()
    return jsonify({"message": "Book returned successfully!"}), 200


# --- Run the application ---
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)