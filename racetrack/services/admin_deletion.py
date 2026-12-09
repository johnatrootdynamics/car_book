from sqlalchemy import delete, select, update

from ..models import db


def delete_record(table, record_id):
    """Delete required dependents and detach optional references in one transaction."""
    references = {}
    for child in db.metadata.tables.values():
        for foreign_key in child.foreign_keys:
            references.setdefault(foreign_key.column.table, []).append(foreign_key)

    visiting = set()

    def remove(parent, parent_id):
        key = (parent.name, parent_id)
        if key in visiting:
            raise ValueError("A required reference prevents deletion.")
        visiting.add(key)
        for foreign_key in references.get(parent, ()):
            column = foreign_key.parent
            child = column.table
            match = column == parent_id
            if column.nullable:
                db.session.execute(update(child).where(match).values({column: None}))
            else:
                child_ids = db.session.execute(
                    select(child.c.id).where(match).with_for_update()
                ).scalars().all()
                for child_id in child_ids:
                    remove(child, child_id)
        db.session.execute(delete(parent).where(parent.c.id == parent_id))
        visiting.remove(key)

    remove(table, record_id)
