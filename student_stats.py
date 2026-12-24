from datetime import datetime, timedelta, date as day
from sqlalchemy import func, desc, and_
from sqlalchemy.orm import Session
from fastapi import HTTPException
from typing import List, Dict, Any
import models


def calculate_study_streak(student_id: int, db: Session) -> int:
    """Calculate consecutive days of study activity"""
    # Get all quiz dates
    quiz_dates = (
        db.query(func.date(models.Quiz.created_at).label("date"))
        .filter(models.Quiz.student_id == student_id)
        .distinct()
        .order_by(desc("date"))
        .all()
    )

    if not quiz_dates:
        return 0

    # Convert to list of dates
    dates = [day.fromisoformat(str(d[0])) for d in quiz_dates]

    # Calculate streak from today (UTC to match stored Quiz.created_at timestamps)
    today = datetime.utcnow().date()
    streak = 0
    current_date = today

    for date in dates:
        if date == current_date:
            streak += 1
            current_date -= timedelta(days=1)
        elif date < current_date:
            break

    return streak


def get_topic_performance(student_id: int, db: Session) -> List[Dict[str, Any]]:
    """Get performance breakdown for the 6 most recently practiced chapters (quizzes + mock tests)."""
    # Query Progress joined to Quiz so BOTH single-chapter quizzes AND multi-chapter mock tests count!
    latest_subquery = (
        db.query(
            models.Progress.chapter_id,
            func.max(models.Quiz.created_at).label("last_quiz_date"),
        )
        .join(models.Quiz, models.Progress.quiz_id == models.Quiz.quiz_id)
        .filter(
            models.Progress.student_id == student_id,
            models.Progress.chapter_id.isnot(None),
        )
        .group_by(models.Progress.chapter_id)
        .subquery("latest_progress")
    )

    results = (
        db.query(
            models.Chapter.chapter_id,
            models.Chapter.chapter_name,
            func.avg(models.Progress.accuracy).label("avg_score"),
        )
        .join(
            latest_subquery,
            models.Chapter.chapter_id == latest_subquery.c.chapter_id,
        )
        .join(
            models.Progress,
            and_(
                models.Progress.student_id == student_id,
                models.Progress.chapter_id == models.Chapter.chapter_id,
            ),
        )
        .group_by(
            models.Chapter.chapter_id,
            models.Chapter.chapter_name,
            latest_subquery.c.last_quiz_date,
        )
        .order_by(desc(latest_subquery.c.last_quiz_date))
        .limit(6)
        .all()
    )

    if not results:
        return []

    topic_data = []
    for chapter_id, chapter_name, avg_score in results:
        words = chapter_name.replace(" and ", " & ").split()
        short_name = " ".join(words[:3]) if len(words) > 3 else chapter_name
        topic_data.append(
            {
                "name": short_name,
                "full_name": chapter_name,
                "score": round(float(avg_score), 1) if avg_score is not None else 0,
            }
        )

    return topic_data


def get_weekly_trend(student_id: int, db: Session) -> List[Dict[str, Any]]:
    """Get performance trend for last 7 days"""
    today = datetime.utcnow().date()
    weekly_data = []

    for i in range(6, -1, -1):  # Last 7 days
        date = today - timedelta(days=i)

        # Get average score for that day
        day_quizzes = (
            db.query(func.avg(models.Quiz.score).label("avg_score"))
            .filter(
                models.Quiz.student_id == student_id,
                func.date(models.Quiz.created_at) == date,
            )
            .first()
        )

        avg_score = float(day_quizzes.avg_score) if day_quizzes.avg_score else 0

        weekly_data.append(
            {
                "day": date.strftime("%a"),  # Mon, Tue, etc.
                "date": date.isoformat(),
                "score": round(avg_score, 1),
            }
        )

    return weekly_data


def get_areas_from_progress(student_id: int, db: Session) -> tuple:
    """Retrieve strong and weak areas from the Progress table."""
    # Get ONE progress record per chapter (the one with highest accuracy)
    subquery = (
        db.query(
            models.Progress.chapter_id,
            func.max(models.Progress.accuracy).label("max_accuracy"),
        )
        .filter(models.Progress.student_id == student_id)
        .group_by(models.Progress.chapter_id)
        .subquery()
    )

    # Join to get the actual progress records with highest accuracy per chapter
    progress_records = (
        db.query(models.Progress)
        .join(
            subquery,
            and_(
                models.Progress.chapter_id == subquery.c.chapter_id,
                models.Progress.accuracy == subquery.c.max_accuracy,
                models.Progress.student_id == student_id,
            ),
        )
        .order_by(desc(models.Progress.accuracy))
        .all()
    )

    if not progress_records:
        return [], []

    strong_areas = []
    weak_areas = []

    # Track chapters we've already added to avoid duplicates
    seen_chapters = set()

    for progress in progress_records:
        # Skip if we've already processed this chapter
        if progress.chapter_id in seen_chapters:
            continue

        seen_chapters.add(progress.chapter_id)

        accuracy = float(progress.accuracy) if progress.accuracy else 0

        # Get chapter name
        chapter = (
            db.query(models.Chapter).filter_by(chapter_id=progress.chapter_id).first()
        )
        chapter_name = (
            chapter.chapter_name if chapter else f"Chapter {progress.chapter_id}"
        )

        # Strong area: >= 80%
        if accuracy >= 80:
            if progress.strong_area and progress.strong_area != "Continue practicing":
                # Extract just the detail part after the colon
                if ": " in progress.strong_area:
                    detail = progress.strong_area.split(": ", 1)[1]
                else:
                    detail = progress.strong_area
            else:
                detail = f"Excellent performance ({accuracy:.1f}%)"
            strong_areas.append(
                {"topic": chapter_name, "detail": detail, "accuracy": accuracy}
            )

        # Weak area: < 80%
        elif accuracy > 0:  # Only include if there's actual data
            if progress.weak_area and progress.weak_area != "No major weak areas":
                # Extract just the detail part after the colon
                if ": " in progress.weak_area:
                    detail = progress.weak_area.split(": ", 1)[1]
                else:
                    detail = progress.weak_area
            else:
                detail = f"Needs improvement ({accuracy:.1f}%)"
            weak_areas.append(
                {"topic": chapter_name, "detail": detail, "accuracy": accuracy}
            )

    # Return top 3 strong and weak areas
    return strong_areas[:3], weak_areas[:3]


def get_recent_activity(student_id: int, db: Session) -> List[Dict[str, Any]]:
    """Get recent quizzes and mock tests clearly tagged by type."""
    recent_quizzes = (
        db.query(models.Quiz)
        .filter(models.Quiz.student_id == student_id)
        .order_by(desc(models.Quiz.created_at))
        .limit(50)
        .all()
    )

    activities = []
    for quiz in recent_quizzes:
        date_str = quiz.created_at.date().isoformat() if quiz.created_at else None

        if quiz.started_at and quiz.ended_at:
            duration = (quiz.ended_at - quiz.started_at).total_seconds()
            time_str = f"{int(duration)}s"
        else:
            time_str = "N/A"

        if quiz.chapter_id is not None:
            chapter = db.query(models.Chapter).filter_by(chapter_id=quiz.chapter_id).first()
            label = chapter.chapter_name if chapter else f"Chapter {quiz.chapter_id}"
            kind = "quiz"
        else:
            ch_count = (
                db.query(func.count(func.distinct(models.Progress.chapter_id)))
                .filter(models.Progress.quiz_id == quiz.quiz_id)
                .scalar()
                or 0
            )
            label = f"Full Mock Test ({ch_count} chapters)" if ch_count else "Full Mock Test"
            kind = "mock"

        activities.append(
            {
                "type": kind,
                "activity": label,
                "date": date_str,
                "score": round(float(quiz.score), 0) if quiz.score is not None else None,
                "time": time_str,
            }
        )

    return activities


def generate_suggestions_from_progress(
    student_id: int, avg_time: float, db: Session
) -> List[Dict[str, str]]:
    """Generate deduplicated, personalized study suggestions from chapter-level accuracy."""
    suggestions = []

    # Group by chapter_id using average accuracy so the SAME chapter never appears twice.
    chapter_avgs = (
        db.query(
            models.Progress.chapter_id,
            func.avg(models.Progress.accuracy).label("avg_acc"),
        )
        .filter(
            models.Progress.student_id == student_id,
            models.Progress.chapter_id.isnot(None),
        )
        .group_by(models.Progress.chapter_id)
        .all()
    )

    weak_rows = sorted(
        [(cid, float(acc)) for cid, acc in chapter_avgs if acc is not None and float(acc) < 80],
        key=lambda pair: pair[1],
    )[:2]

    for cid, acc in weak_rows:
        chapter = db.query(models.Chapter).filter_by(chapter_id=cid).first()
        chapter_name = chapter.chapter_name if chapter else f"Chapter {cid}"
        suggestions.append(
            {
                "title": f"Focus on {chapter_name}",
                "detail": f"Average accuracy: {acc:.1f}%. Practice 10 NEET MCQs daily and revise NCERT notes.",
            }
        )

    if avg_time > 180:
        suggestions.append(
            {
                "title": "Improve quiz speed",
                "detail": "Take timed quizzes to improve pacing to under 150 seconds.",
            }
        )

    strong_rows = sorted(
        [(cid, float(acc)) for cid, acc in chapter_avgs if acc is not None and float(acc) >= 80],
        key=lambda pair: -pair[1],
    )
    if strong_rows and len(suggestions) < 3:
        cid, acc = strong_rows[0]
        chapter = db.query(models.Chapter).filter_by(chapter_id=cid).first()
        chapter_name = chapter.chapter_name if chapter else f"Chapter {cid}"
        suggestions.append(
            {
                "title": f"Maintain excellence in {chapter_name}",
                "detail": f"Strong {acc:.1f}% average accuracy! Keep revising to retain mastery.",
            }
        )

    if not suggestions:
        suggestions.append(
            {
                "title": "Keep up the great work!",
                "detail": "Continue your consistent study habits and regular practice.",
            }
        )

    return suggestions[:3]


def get_student_statistics(student_id: int, db: Session):
    """
    Get comprehensive statistics for a student using BOTH quizzes data AND progress table.
    Progress table provides pre-calculated strong/weak areas based on 80% threshold.
    """

    # Check if student exists
    student = db.query(models.Student).filter_by(student_id=student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")

    # Get all quizzes for this student
    quizzes = db.query(models.Quiz).filter_by(student_id=student_id).all()

    # Get all doubts for this student
    doubts = db.query(models.Doubt).filter_by(student_id=student_id).all()

    # Calculate basic quiz statistics
    quiz_count = len(quizzes)
    if quiz_count > 0:
        scores = [float(q.score) for q in quizzes if q.score is not None]
        avg_score = sum(scores) / len(scores) if scores else 0
        best_score = max(scores) if scores else 0

        # Calculate average time per quiz (in seconds)
        times = []
        for q in quizzes:
            if q.started_at and q.ended_at:
                duration = (q.ended_at - q.started_at).total_seconds()
                times.append(duration)

        avg_time = sum(times) / len(times) if times else 0
        fastest_time = min(times) if times else 0
    else:
        avg_score = 0
        best_score = 0
        avg_time = 0
        fastest_time = 0

    # Calculate doubt resolution rate
    doubt_count = len(doubts)
    resolved_doubts = (
        db.query(models.Doubt)
        .filter(
            models.Doubt.student_id == student_id,
            models.Doubt.doubt_id.in_(db.query(models.Response.doubt_id).distinct()),
        )
        .count()
    )

    doubt_resolution_rate = (
        (resolved_doubts / doubt_count * 100) if doubt_count > 0 else 0
    )

    # Calculate study streak
    study_streak = calculate_study_streak(student_id, db)

    # Get topic-wise performance (from quizzes)
    topic_performance = get_topic_performance(student_id, db)

    # Get weekly trend
    weekly_trend = get_weekly_trend(student_id, db)

    # Get strong and weak areas from PROGRESS TABLE
    strong_areas, weak_areas = get_areas_from_progress(student_id, db)

    # Get recent activity
    recent_activity = get_recent_activity(student_id, db)

    # Generate personalized suggestions based on progress data
    suggestions = generate_suggestions_from_progress(student_id, avg_time, db)

    mock_count = sum(1 for q in quizzes if q.chapter_id is None)
    chapter_quiz_count = quiz_count - mock_count
    chapters_practiced = (
        db.query(func.count(func.distinct(models.Progress.chapter_id)))
        .filter(
            models.Progress.student_id == student_id,
            models.Progress.chapter_id.isnot(None),
        )
        .scalar()
        or 0
    )
    total_chapters = db.query(func.count(models.Chapter.chapter_id)).scalar() or 79

    return {
        "student_id": student_id,
        "summary": {
            "study_streak": study_streak,
            "average_score": round(avg_score, 1),
            "avg_quiz_time": round(avg_time, 0),
            "doubt_resolution_rate": round(doubt_resolution_rate, 0),
            "doubts_asked": doubt_count,
            "chapters_practiced": chapters_practiced,
            "total_chapters": total_chapters,
        },
        "performance": {
            "quizzes_completed": quiz_count,
            "chapter_quizzes_completed": chapter_quiz_count,
            "mock_tests_completed": mock_count,
            "average_score": round(avg_score, 1),
            "best_score": round(best_score, 1),
            "avg_time_per_quiz": round(avg_time, 0),
            "fastest_completion": round(fastest_time, 0),
        },
        "topic_performance": topic_performance,
        "weekly_trend": weekly_trend,
        "strong_areas": strong_areas,
        "weak_areas": weak_areas,
        "recent_activity": recent_activity,
        "quiz_activity": [a for a in recent_activity if a.get("type") == "quiz"],
        "mock_activity": [a for a in recent_activity if a.get("type") == "mock"],
        "suggestions": suggestions,
    }
