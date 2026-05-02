from flask import Flask, render_template, redirect, url_for, request, flash, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_bcrypt import Bcrypt
from datetime import datetime, timedelta
import json
import os

app = Flask(__name__)
app.config['SECRET_KEY'] = 'exam_proctor_secret_key_2024_secure'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///examproctor.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'

@app.template_filter('from_json')
def from_json_filter(value):
    try:
        return json.loads(value)
    except Exception:
        return []

# ─────────────────────────────────────────────
# MODELS
# ─────────────────────────────────────────────

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default='student')  # 'student' or 'admin'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    attempts = db.relationship('ExamAttempt', backref='student', lazy=True)

class Exam(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    duration = db.Column(db.Integer, default=60)  # minutes
    passing_score = db.Column(db.Integer, default=60)  # percentage
    is_active = db.Column(db.Boolean, default=True)
    max_attempts = db.Column(db.Integer, default=1)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    questions = db.relationship('Question', backref='exam', lazy=True, cascade='all, delete-orphan')
    attempts = db.relationship('ExamAttempt', backref='exam', lazy=True)

class Question(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    option_a = db.Column(db.String(500), nullable=False)
    option_b = db.Column(db.String(500), nullable=False)
    option_c = db.Column(db.String(500), nullable=False)
    option_d = db.Column(db.String(500), nullable=False)
    correct = db.Column(db.String(1), nullable=False)  # 'A','B','C','D'
    marks = db.Column(db.Integer, default=1)

class ExamAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), nullable=False)
    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    submitted_at = db.Column(db.DateTime)
    score = db.Column(db.Float, default=0)
    total_marks = db.Column(db.Integer, default=0)
    percentage = db.Column(db.Float, default=0)
    passed = db.Column(db.Boolean, default=False)
    answers = db.Column(db.Text, default='{}')  # JSON
    violations = db.Column(db.Text, default='[]')  # JSON list
    tab_switches = db.Column(db.Integer, default=0)
    status = db.Column(db.String(20), default='in_progress')  # 'in_progress','submitted','terminated'

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ─────────────────────────────────────────────
# AUTH ROUTES
# ─────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        role = request.form.get('role', 'student')

        if not name or not email or not password:
            flash('All fields are required.', 'danger')
            return redirect(url_for('register'))

        if User.query.filter_by(email=email).first():
            flash('Email already registered. Please login.', 'warning')
            return redirect(url_for('login'))

        hashed = bcrypt.generate_password_hash(password).decode('utf-8')
        user = User(name=name, email=email, password=hashed, role=role)
        db.session.add(user)
        db.session.commit()
        flash('Account created! Please login.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        user = User.query.filter_by(email=email).first()
        if user and bcrypt.check_password_hash(user.password, password):
            login_user(user)
            return redirect(url_for('dashboard'))
        flash('Invalid email or password.', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('index'))

# ─────────────────────────────────────────────
# DASHBOARD
# ─────────────────────────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    if current_user.role == 'admin':
        exams = Exam.query.filter_by(created_by=current_user.id).all()
        total_attempts = ExamAttempt.query.join(Exam).filter(Exam.created_by == current_user.id).count()
        total_questions = sum(len(e.questions) for e in exams)
        return render_template('admin_dashboard.html', exams=exams, total_attempts=total_attempts, total_questions=total_questions)
    else:
        available_exams = Exam.query.filter_by(is_active=True).all()
        my_attempts = ExamAttempt.query.filter_by(student_id=current_user.id).order_by(ExamAttempt.started_at.desc()).all()
        
        # Calculate how many times each exam was taken
        taken_counts = {}
        for a in my_attempts:
            if a.status in ['submitted', 'terminated']:
                taken_counts[a.exam_id] = taken_counts.get(a.exam_id, 0) + 1
        
        return render_template('student_dashboard.html', exams=available_exams, attempts=my_attempts, taken_counts=taken_counts)

# ─────────────────────────────────────────────
# ADMIN — MANAGE EXAMS
# ─────────────────────────────────────────────

@app.route('/admin/exam/create', methods=['GET', 'POST'])
@login_required
def create_exam():
    if current_user.role != 'admin':
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        duration = int(request.form.get('duration', 60))
        passing_score = int(request.form.get('passing_score', 60))
        if not title:
            flash('Exam title is required.', 'danger')
            return redirect(url_for('create_exam'))
        
        max_attempts = int(request.form.get('max_attempts', 1))
        exam = Exam(title=title, description=description, duration=duration,
                    passing_score=passing_score, max_attempts=max_attempts, created_by=current_user.id)
        db.session.add(exam)
        db.session.commit()
        flash('Exam created! Now add questions.', 'success')
        return redirect(url_for('manage_questions', exam_id=exam.id))
    return render_template('create_exam.html')

@app.route('/admin/exam/<int:exam_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_exam(exam_id):
    if current_user.role != 'admin':
        return redirect(url_for('dashboard'))
    exam = Exam.query.get_or_404(exam_id)
    if exam.created_by != current_user.id:
        flash('Unauthorized.', 'danger')
        return redirect(url_for('dashboard'))
        
    if request.method == 'POST':
        exam.title = request.form.get('title', '').strip()
        exam.description = request.form.get('description', '').strip()
        exam.duration = int(request.form.get('duration', 60))
        exam.passing_score = int(request.form.get('passing_score', 60))
        exam.max_attempts = int(request.form.get('max_attempts', 1))
        
        db.session.commit()
        flash('Exam settings updated!', 'success')
        return redirect(url_for('dashboard'))
        
    return render_template('edit_exam.html', exam=exam)

@app.route('/admin/exam/<int:exam_id>/questions', methods=['GET', 'POST'])
@login_required
def manage_questions(exam_id):
    if current_user.role != 'admin':
        return redirect(url_for('dashboard'))
    exam = Exam.query.get_or_404(exam_id)
    if request.method == 'POST':
        text = request.form.get('text', '').strip()
        option_a = request.form.get('option_a', '').strip()
        option_b = request.form.get('option_b', '').strip()
        option_c = request.form.get('option_c', '').strip()
        option_d = request.form.get('option_d', '').strip()
        correct = request.form.get('correct', 'A').upper()
        marks = int(request.form.get('marks', 1))
        if text and option_a and option_b and option_c and option_d:
            q = Question(exam_id=exam_id, text=text, option_a=option_a,
                         option_b=option_b, option_c=option_c, option_d=option_d,
                         correct=correct, marks=marks)
            db.session.add(q)
            db.session.commit()
            flash('Question added!', 'success')
        return redirect(url_for('manage_questions', exam_id=exam_id))
    return render_template('manage_questions.html', exam=exam)

@app.route('/admin/exam/<int:exam_id>/question/<int:q_id>/delete', methods=['POST'])
@login_required
def delete_question(exam_id, q_id):
    if current_user.role != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403
    q = Question.query.get_or_404(q_id)
    db.session.delete(q)
    db.session.commit()
    return jsonify({'success': True})

@app.route('/admin/exam/<int:exam_id>/toggle', methods=['POST'])
@login_required
def toggle_exam(exam_id):
    if current_user.role != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403
    exam = Exam.query.get_or_404(exam_id)
    exam.is_active = not exam.is_active
    db.session.commit()
    return jsonify({'active': exam.is_active})

@app.route('/admin/exam/<int:exam_id>/delete', methods=['POST'])
@login_required
def delete_exam(exam_id):
    if current_user.role != 'admin':
        return redirect(url_for('dashboard'))
    exam = Exam.query.get_or_404(exam_id)
    db.session.delete(exam)
    db.session.commit()
    flash('Exam deleted.', 'info')
    return redirect(url_for('dashboard'))

@app.route('/admin/exam/<int:exam_id>/results')
@login_required
def exam_results(exam_id):
    if current_user.role != 'admin':
        return redirect(url_for('dashboard'))
    exam = Exam.query.get_or_404(exam_id)
    attempts = ExamAttempt.query.filter_by(exam_id=exam_id).order_by(ExamAttempt.started_at.desc()).all()
    return render_template('exam_results.html', exam=exam, attempts=attempts)

@app.route('/admin/attempt/<int:attempt_id>/detail')
@login_required
def attempt_detail(attempt_id):
    attempt = ExamAttempt.query.get_or_404(attempt_id)
    if current_user.role != 'admin' and attempt.student_id != current_user.id:
        return redirect(url_for('dashboard'))
    exam = attempt.exam
    questions = exam.questions
    answers = json.loads(attempt.answers)
    violations = json.loads(attempt.violations)
    return render_template('attempt_detail.html', attempt=attempt, exam=exam,
                           questions=questions, answers=answers, violations=violations)

# ─────────────────────────────────────────────
# STUDENT — TAKE EXAM
# ─────────────────────────────────────────────

@app.route('/exam/<int:exam_id>/start', methods=['POST'])
@login_required
def start_exam(exam_id):
    if current_user.role == 'admin':
        return redirect(url_for('dashboard'))
    exam = Exam.query.get_or_404(exam_id)
    if not exam.is_active:
        flash('This exam is not available.', 'warning')
        return redirect(url_for('dashboard'))
    if not exam.questions:
        flash('This exam has no questions yet.', 'warning')
        return redirect(url_for('dashboard'))

    # Check for existing in-progress attempt
    existing = ExamAttempt.query.filter_by(student_id=current_user.id, exam_id=exam_id, status='in_progress').first()
    if existing:
        # Check if it has expired
        elapsed = (datetime.utcnow() - existing.started_at).total_seconds()
        if elapsed > exam.duration * 60 + 30: # Allow 30s grace for server lag
            existing.status = 'terminated'
            db.session.commit()
            # After terminating, we fall through to check finished_count below
        else:
            return redirect(url_for('take_exam', attempt_id=existing.id))


    # Count finished attempts
    finished_count = ExamAttempt.query.filter_by(student_id=current_user.id, exam_id=exam_id).filter(ExamAttempt.status != 'in_progress').count()
    if finished_count >= exam.max_attempts:
        flash('You have reached the maximum number of attempts for this exam.', 'danger')
        return redirect(url_for('dashboard'))

    attempt = ExamAttempt(student_id=current_user.id, exam_id=exam_id,
                          total_marks=sum(q.marks for q in exam.questions))
    db.session.add(attempt)
    db.session.commit()
    return redirect(url_for('take_exam', attempt_id=attempt.id))

@app.route('/exam/take/<int:attempt_id>')
@login_required
def take_exam(attempt_id):
    attempt = ExamAttempt.query.get_or_404(attempt_id)
    if attempt.student_id != current_user.id:
        return redirect(url_for('dashboard'))
    if attempt.status != 'in_progress':
        return redirect(url_for('view_result', attempt_id=attempt_id))
    exam = attempt.exam
    elapsed = (datetime.utcnow() - attempt.started_at).total_seconds()
    remaining = max(0, exam.duration * 60 - elapsed)
    answers = json.loads(attempt.answers)
    return render_template('take_exam.html', attempt=attempt, exam=exam,
                           questions=exam.questions, remaining=int(remaining), answers=answers)

@app.route('/exam/save_answer', methods=['POST'])
@login_required
def save_answer():
    data = request.get_json()
    attempt_id = data.get('attempt_id')
    question_id = str(data.get('question_id'))
    answer = data.get('answer', '').upper()
    attempt = ExamAttempt.query.get_or_404(attempt_id)
    if attempt.student_id != current_user.id or attempt.status != 'in_progress':
        return jsonify({'error': 'Invalid'}), 400
    answers = json.loads(attempt.answers)
    answers[question_id] = answer
    attempt.answers = json.dumps(answers)
    db.session.commit()
    return jsonify({'success': True})

@app.route('/exam/log_violation', methods=['POST'])
@login_required
def log_violation():
    data = request.get_json()
    attempt_id = data.get('attempt_id')
    violation_type = data.get('type', 'unknown')
    attempt = ExamAttempt.query.get_or_404(attempt_id)
    if attempt.student_id != current_user.id:
        return jsonify({'error': 'Invalid'}), 400
    violations = json.loads(attempt.violations)
    violations.append({'type': violation_type, 'time': datetime.utcnow().isoformat()})
    attempt.violations = json.dumps(violations)
    if violation_type == 'tab_switch':
        attempt.tab_switches += 1
    db.session.commit()
    return jsonify({'success': True, 'total_violations': len(violations)})

@app.route('/exam/submit/<int:attempt_id>', methods=['POST'])
@login_required
def submit_exam(attempt_id):
    attempt = ExamAttempt.query.get_or_404(attempt_id)
    if attempt.student_id != current_user.id or attempt.status != 'in_progress':
        return jsonify({'error': 'Invalid'}), 400
    exam = attempt.exam
    answers = json.loads(attempt.answers)
    score = 0
    for q in exam.questions:
        user_ans = answers.get(str(q.id), '')
        if user_ans == q.correct:
            score += q.marks
    attempt.score = score
    attempt.total_marks = sum(q.marks for q in exam.questions)
    attempt.percentage = round((score / attempt.total_marks * 100) if attempt.total_marks else 0, 2)
    attempt.passed = attempt.percentage >= exam.passing_score
    attempt.submitted_at = datetime.utcnow()
    status = request.get_json() or {}
    attempt.status = status.get('status', 'submitted')
    db.session.commit()
    return jsonify({'success': True, 'redirect': url_for('view_result', attempt_id=attempt_id)})

@app.route('/result/<int:attempt_id>')
@login_required
def view_result(attempt_id):
    attempt = ExamAttempt.query.get_or_404(attempt_id)
    if attempt.student_id != current_user.id and current_user.role != 'admin':
        return redirect(url_for('dashboard'))
    exam = attempt.exam
    questions = exam.questions
    answers = json.loads(attempt.answers)
    violations = json.loads(attempt.violations)
    return render_template('result.html', attempt=attempt, exam=exam,
                           questions=questions, answers=answers, violations=violations)

# ─────────────────────────────────────────────
# INIT DB + SEED
# ─────────────────────────────────────────────

def seed_data():
    if User.query.first():
        return
    # Admin
    admin_pw = bcrypt.generate_password_hash('admin123').decode('utf-8')
    admin = User(name='Administrator', email='admin@examproctor.com', password=admin_pw, role='admin')
    db.session.add(admin)
    db.session.flush()

    # Sample exam
    exam = Exam(title='Python Fundamentals', description='Test your Python basics!',
                duration=10, passing_score=60, created_by=admin.id)
    db.session.add(exam)
    db.session.flush()

    questions = [
        ('What is the output of print(2**3)?', '6', '8', '9', '16', 'B'),
        ('Which keyword defines a function in Python?', 'fun', 'define', 'def', 'function', 'C'),
        ('What data type is the result of: type([])?', 'tuple', 'array', 'dict', 'list', 'D'),
        ('Which is used to handle exceptions?', 'catch', 'try-except', 'handle', 'error', 'B'),
        ('What does len("hello") return?', '4', '5', '6', '7', 'B'),
    ]
    for q in questions:
        db.session.add(Question(exam_id=exam.id, text=q[0], option_a=q[1],
                                option_b=q[2], option_c=q[3], option_d=q[4], correct=q[5]))
    db.session.commit()
    print("[OK] Seed data created - admin@examproctor.com / admin123")

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        seed_data()
    app.run(debug=True, port=5000)
