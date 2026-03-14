# ============================================
# CARBON EMISSION TRACKER - Backend (Flask)
# ============================================

from flask import Flask, render_template, request, redirect, url_for, jsonify, make_response
import mysql.connector
from mysql.connector import Error, IntegrityError
from datetime import date
import os
from dotenv import load_dotenv


app = Flask(__name__)

load_dotenv() 

# ============================================
# DATABASE CONNECTION
# ============================================

def get_db():
    return mysql.connector.connect(
        host="localhost",
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME")
    )

# ============================================
# HELPER: Query Executor
# ============================================

def query_dict(query, params=None, fetchone=False):
    conn = None
    cur = None

    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)

        cur.execute(query, params or ())

        if cur.with_rows:
            result = cur.fetchone() if fetchone else cur.fetchall()
        else:
            result = None

        conn.commit()
        return result

    except Error as e:
        print("DATABASE ERROR:", e)
        raise e

    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

# ============================================
# GOALS HELPER: Compute progress
# ============================================

def compute_goal_progress(goal):
    try:

        user_id = goal['user_id']
        category_id = goal.get('category_id')

        start_date = goal.get('start_date') or "1970-01-01"
        end_date = goal.get('end_date') or date.today().isoformat()

        if category_id is None:

            q = """
                SELECT COALESCE(SUM(emission),0) AS total
                FROM activities
                WHERE user_id=%s
                AND activity_date BETWEEN %s AND %s
            """

            res = query_dict(q,(user_id,start_date,end_date),fetchone=True)

        else:

            q = """
                SELECT COALESCE(SUM(a.emission),0) AS total
                FROM activities a
                JOIN emission_factors ef ON a.factor_id = ef.factor_id
                WHERE a.user_id=%s
                AND ef.category_id=%s
                AND a.activity_date BETWEEN %s AND %s
            """

            res = query_dict(q,(user_id,category_id,start_date,end_date),fetchone=True)

        current = float(res['total']) if res else 0.0
        target = float(goal.get('target_emission') or 0)

        progress_pct = (current/target*100) if target>0 else 0
        remaining = max(0,target-current)

        return {
            "current_emission": round(current,2),
            "target_emission": round(target,2),
            "progress_pct": round(progress_pct,1),
            "remaining_emission": round(remaining,2)
        }

    except Exception as e:
        print("GOAL PROGRESS ERROR:",e)

        return {
            "current_emission":0,
            "target_emission":0,
            "progress_pct":0,
            "remaining_emission":0
        }


# MAIN DASHBOARD


@app.route('/')
def index():
    try:
        # Fetch users
        users = query_dict("SELECT * FROM users ORDER BY name")

        # Fetch recent activities
        activities = query_dict("""
            SELECT
                a.activity_id,
                u.name AS user_name,
                c.category_name,
                ef.activity_type,
                a.amount,
                ef.unit,
                a.emission,
                a.activity_date,
                a.note
            FROM activities a
            JOIN users u ON a.user_id=u.user_id
            JOIN emission_factors ef ON a.factor_id=ef.factor_id
            JOIN activity_categories c ON ef.category_id=c.category_id
            ORDER BY a.activity_date DESC, a.created_at DESC
            LIMIT 20
        """)

        # Fetch overall stats
        stats = query_dict(
            "SELECT COALESCE(SUM(emission),0) AS total, COUNT(*) AS count FROM activities",
            fetchone=True
        )

        # Fetch goals
        goals_data = query_dict("""
            SELECT g.*, u.name AS user_name, ac.category_name
            FROM goals g
            JOIN users u ON g.user_id=u.user_id
            LEFT JOIN activity_categories ac ON g.category_id=ac.category_id
            ORDER BY g.start_date DESC
        """)

        # Compute progress WITHOUT overwriting status
        goals_with_progress = []
        for g in (goals_data or []):
            progress = compute_goal_progress(g)
            goal_copy = g.copy()          # Preserve original keys like 'status'
            goal_copy.update(progress)
            goals_with_progress.append(goal_copy)

        resp = make_response(render_template(
            "index.html",
            users=users,
            activities=activities,
            goals=goals_with_progress,
            total=float(stats['total']) if stats else 0,
            count=int(stats['count']) if stats else 0,
            today=date.today().isoformat()
        ))

        # Disable caching so updates show immediately
        resp.headers['Cache-Control'] = "no-cache, no-store, must-revalidate"

        return resp

    except Error as e:
        return render_template(
            "error.html",
            message=f"Database error: {e}"
        )

# ============================================
# ADD USER
# ============================================

@app.route('/add_user',methods=['POST'])
def add_user():

    name = request.form.get("name","").strip()
    email = request.form.get("email","").strip().lower()

    if name and email:

        try:

            query_dict(
                "INSERT INTO users (name,email) VALUES (%s,%s)",
                (name,email)
            )

        except IntegrityError as e:

            if e.errno == 1062:
                return render_template(
                    "error.html",
                    message=f"Email {email} already exists"
                )

        except Error as e:

            return render_template(
                "error.html",
                message=f"Database error: {e}"
            )

    return redirect(url_for("index"))

# ============================================
# API: FACTORS
# ============================================

@app.route('/api/factors')
def api_factors():

    factors = query_dict("""

        SELECT
        ef.factor_id,
        ef.activity_type,
        ef.unit,
        ac.category_name

        FROM emission_factors ef
        JOIN activity_categories ac
        ON ef.category_id=ac.category_id

        ORDER BY ef.activity_type

    """)

    return jsonify({
        "status":"ok",
        "factors":factors
    })

# ============================================
# ADD ACTIVITY
# ============================================

@app.route('/add',methods=['POST'])
def add_activity():

    try:

        user_id = int(request.form['user_id'])
        factor_id = int(request.form['factor_id'])

        amount = float(request.form.get('amount',0))
        activity_date = request.form.get('date') or date.today().isoformat()
        note = request.form.get('note')

        factor = query_dict(
            "SELECT factor_value FROM emission_factors WHERE factor_id=%s",
            (factor_id,),
            fetchone=True
        )

        emission = round(amount*float(factor['factor_value']),4) if factor else 0

        query_dict("""

            INSERT INTO activities
            (user_id,factor_id,amount,emission,activity_date,note)

            VALUES
            (%s,%s,%s,%s,%s,%s)

        """,(user_id,factor_id,amount,emission,activity_date,note))

        return redirect(url_for("index"))

    except Exception as e:

        return render_template(
            "error.html",
            message=f"Activity error: {e}"
        )

# ============================================
# CREATE GOAL
# ============================================

@app.route('/goals/create',methods=['POST'])
@app.route('/add_goal',methods=['POST'])
def create_goal():

    try:

        user_id = int(request.form['user_id'])

        goal_name = request.form.get("goal_name","New Goal")[:150]
        target_emission = float(request.form.get("target_emission",0))

        start_date = request.form.get("start_date") or date.today().isoformat()
        end_date = request.form.get("end_date")

        cat = request.form.get("category_id")
        cat_id = int(cat) if cat and cat not in ("","None") else None

        query_dict("""

            INSERT INTO goals
            (user_id,category_id,goal_name,target_emission,start_date,end_date,status)

            VALUES
            (%s,%s,%s,%s,%s,%s,'Active')

        """,(user_id,cat_id,goal_name,target_emission,start_date,end_date))

        return redirect(url_for("index"))

    except Exception as e:

        return render_template(
            "error.html",
            message=f"Goal creation error: {e}"
        )

# ============================================
# GOAL DETAIL
# ============================================

@app.route('/goals/<int:goal_id>')
def goal_detail(goal_id):

    try:

        g = query_dict("""

            SELECT
            g.*,
            u.name AS user_name,
            ac.category_name

            FROM goals g
            JOIN users u ON g.user_id=u.user_id
            LEFT JOIN activity_categories ac
            ON g.category_id=ac.category_id

            WHERE g.goal_id=%s

        """,(goal_id,),fetchone=True)

        if not g:
            return render_template("error.html",message="Goal not found")

        g.update(compute_goal_progress(g))

        stats = query_dict(
            "SELECT SUM(emission) AS total_emission, COUNT(*) AS count FROM activities",
            fetchone=True
        )

        return render_template(
            "goal_detail.html",
            goal=g,
            total=float(stats['total_emission']) if stats else 0,
            count=int(stats['count']) if stats else 0
        )

    except Exception as e:

        return render_template(
            "error.html",
            message=f"Goal detail error: {e}"
        )

# ============================================
# UPDATE GOAL STATUS
# ============================================
@app.route('/goals/<int:goal_id>/update_status', methods=['POST'])
def update_goal_status(goal_id):
    try:
        status = request.form.get("status")

        if not status:
            return render_template("error.html", message="Status not provided")

        query_dict(
            "UPDATE goals SET status=%s WHERE goal_id=%s",
            (status, goal_id)
        )

        return redirect(url_for("goal_detail", goal_id=goal_id))

    except Exception as e:
        return render_template(
            "error.html",
            message=f"Update error: {e}"
        )
# ============================================
# DELETE GOAL
# ============================================

@app.route('/goals/<int:goal_id>/delete',methods=['POST'])
def delete_goal(goal_id):

    query_dict(
        "DELETE FROM goals WHERE goal_id=%s",
        (goal_id,)
    )

    return redirect(url_for("index"))

# ============================================
# REPORT PAGE
# ============================================

@app.route('/report')
def report():

    user_stats = query_dict("""

        SELECT
        u.name,
        COUNT(a.activity_id) AS activities,
        COALESCE(SUM(a.emission),0) AS total_emission

        FROM users u
        LEFT JOIN activities a
        ON u.user_id=a.user_id

        GROUP BY u.user_id
        ORDER BY total_emission DESC

    """)

    overall = query_dict(
        "SELECT SUM(emission) AS total_emission, COUNT(*) AS total_activities FROM activities",
        fetchone=True
    )

    return render_template(
        "report.html",
        user_stats=user_stats,
        overall=overall
    )

# ============================================
# RECOMMENDATIONS
# ============================================

@app.route('/recommendations')
def recommendations():

    recs = query_dict("""

        SELECT
        r.*,
        ac.category_name

        FROM recommendations r
        LEFT JOIN activity_categories ac
        ON r.category_id=ac.category_id

    """)

    return render_template(
        "recommendations.html",
        recs=recs
    )

# ============================================
# RUN APP
# ============================================

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=True
    )