from sqlalchemy.exc import IntegrityError

from ..models import TrackRunVote, db


def run_vote_summary(run, user_id=None):
    return {
        "up": sum(vote.vote == 1 for vote in run.votes),
        "down": sum(vote.vote == -1 for vote in run.votes),
        "mine": next((vote.vote for vote in run.votes if vote.user_id == user_id), None),
    }


def record_run_vote(event, run, user_id, value):
    if not event.run_voting_enabled:
        return "Run voting is currently disabled for this event.", 403
    if TrackRunVote.query.filter_by(run_id=run.id, user_id=user_id).first():
        return "You already rated this run.", 409
    if type(value) is not int or value not in {-1, 1}:
        return "Choose thumbs up or thumbs down.", 400
    db.session.add(TrackRunVote(run_id=run.id, user_id=user_id, vote=value))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return "You already rated this run.", 409
    return "Your run rating was recorded.", 200
