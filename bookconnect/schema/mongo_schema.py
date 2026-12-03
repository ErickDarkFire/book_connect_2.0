from pymongo import ASCENDING, DESCENDING, TEXT

STATUSES = ["want_to_read", "currently_reading", "read"]

USERS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "username", "email", "display_name", "created_at"],
        "properties": {
            "_id": {"bsonType": "string", "pattern": "^usr_[A-Za-z0-9]{3,}$"},
            "username": {"bsonType": "string", "minLength": 3, "maxLength": 30, "pattern": "^[a-z0-9_]+$"},
            "email": {"bsonType": "string", "pattern": "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"},
            "display_name": {"bsonType": "string", "minLength": 1, "maxLength": 60},
            "bio": {"bsonType": "string", "maxLength": 500},
            "favorite_genres": {
                "bsonType": "array",
                "maxItems": 10,
                "uniqueItems": True,
                "items": {"bsonType": "string"},
            },
            "preferences": {
                "bsonType": "object",
                "properties": {
                    "language": {"enum": ["es", "en"]},
                    "theme": {"enum": ["light", "dark"]},
                },
            },
            "stats": {
                "bsonType": "object",
                "properties": {
                    "books_read": {"bsonType": ["int", "long"], "minimum": 0},
                    "reviews_count": {"bsonType": ["int", "long"], "minimum": 0},
                    "followers_count": {"bsonType": ["int", "long"], "minimum": 0},
                    "following_count": {"bsonType": ["int", "long"], "minimum": 0},
                },
            },
            "active": {"bsonType": "bool"},
            "deactivated_at": {"bsonType": "date"},
            "created_at": {"bsonType": "date"},
        },
    }
}

BOOKS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "title", "authors", "genres", "description", "published_year", "page_count"],
        "properties": {
            "_id": {"bsonType": "string", "pattern": "^bk_[A-Za-z0-9]{3,}$"},
            "title": {"bsonType": "string", "minLength": 1, "maxLength": 200},
            "authors": {"bsonType": "array", "minItems": 1, "maxItems": 6, "items": {"bsonType": "string"}},
            "genres": {
                "bsonType": "array",
                "minItems": 1,
                "maxItems": 5,
                "uniqueItems": True,
                "items": {"bsonType": "string"},
            },
            "description": {"bsonType": "string", "minLength": 20, "maxLength": 4000},
            "published_year": {"bsonType": ["int", "long"], "minimum": -3000, "maximum": 2100},
            "page_count": {"bsonType": ["int", "long"], "minimum": 1},
            "tags": {"bsonType": "array", "items": {"bsonType": "string"}},
            "cover_url": {"bsonType": "string"},
            "rating_summary": {
                "bsonType": "object",
                "required": ["avg", "count"],
                "properties": {
                    "avg": {"bsonType": ["double", "int", "long"], "minimum": 0, "maximum": 5},
                    "count": {"bsonType": ["int", "long"], "minimum": 0},
                },
            },
        },
    }
}

READING_LISTS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "user_id", "book_id", "status", "added_at", "updated_at", "book"],
        "properties": {
            "_id": {"bsonType": "string"},
            "user_id": {"bsonType": "string", "pattern": "^usr_[A-Za-z0-9]{3,}$"},
            "book_id": {"bsonType": "string", "pattern": "^bk_[A-Za-z0-9]{3,}$"},
            "status": {"enum": STATUSES},
            "progress_pages": {"bsonType": ["int", "long"], "minimum": 0},
            "added_at": {"bsonType": "date"},
            "updated_at": {"bsonType": "date"},
            "started_at": {"bsonType": "date"},
            "finished_at": {"bsonType": "date"},
            "book": {
                "bsonType": "object",
                "required": ["title", "authors"],
                "properties": {
                    "title": {"bsonType": "string"},
                    "authors": {"bsonType": "array", "items": {"bsonType": "string"}},
                    "cover_url": {"bsonType": "string"},
                },
            },
        },
    }
}

REVIEWS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "user_id", "book_id", "rating", "created_at", "updated_at", "user"],
        "properties": {
            "_id": {"bsonType": "string", "pattern": "^rev_[A-Za-z0-9]{3,}$"},
            "user_id": {"bsonType": "string", "pattern": "^usr_[A-Za-z0-9]{3,}$"},
            "book_id": {"bsonType": "string", "pattern": "^bk_[A-Za-z0-9]{3,}$"},
            "rating": {"bsonType": ["int", "long"], "minimum": 1, "maximum": 5},
            "text": {"bsonType": "string", "maxLength": 5000},
            "created_at": {"bsonType": "date"},
            "updated_at": {"bsonType": "date"},
            "user": {
                "bsonType": "object",
                "required": ["username"],
                "properties": {
                    "username": {"bsonType": "string"},
                    "display_name": {"bsonType": "string"},
                },
            },
        },
    }
}

COLLECTIONS = {
    "users": USERS_VALIDATOR,
    "books": BOOKS_VALIDATOR,
    "reading_lists": READING_LISTS_VALIDATOR,
    "reviews": REVIEWS_VALIDATOR,
}


def _ensure_collection(db, name, validator):
    if name in db.list_collection_names():
        db.command("collMod", name, validator=validator, validationLevel="strict", validationAction="error")
    else:
        db.create_collection(name, validator=validator, validationLevel="strict", validationAction="error")


def create_mongo_schema(db, reset=False):
    if reset:
        for name in COLLECTIONS:
            db.drop_collection(name)
    for name, validator in COLLECTIONS.items():
        _ensure_collection(db, name, validator)

    db.users.create_index([("username", ASCENDING)], unique=True, name="ux_users_username")
    db.users.create_index([("email", ASCENDING)], unique=True, name="ux_users_email")
    db.users.create_index([("favorite_genres", ASCENDING)], name="ix_users_favorite_genres")

    db.books.create_index(
        [("title", TEXT), ("authors", TEXT), ("description", TEXT)],
        weights={"title": 10, "authors": 5, "description": 1},
        default_language="none",
        name="ix_books_text",
    )
    db.books.create_index([("genres", ASCENDING), ("rating_summary.avg", DESCENDING)], name="ix_books_genre_rating")
    db.books.create_index([("title", ASCENDING), ("published_year", ASCENDING)], unique=True, name="ux_books_title_year")

    db.reading_lists.create_index([("user_id", ASCENDING), ("book_id", ASCENDING)], unique=True, name="ux_lists_user_book")
    db.reading_lists.create_index(
        [("user_id", ASCENDING), ("status", ASCENDING), ("updated_at", DESCENDING)], name="ix_lists_user_status_updated"
    )
    db.reading_lists.create_index([("book_id", ASCENDING), ("status", ASCENDING)], name="ix_lists_book_status")

    db.reviews.create_index([("user_id", ASCENDING), ("book_id", ASCENDING)], unique=True, name="ux_reviews_user_book")
    db.reviews.create_index([("book_id", ASCENDING), ("created_at", DESCENDING)], name="ix_reviews_book_created")
    db.reviews.create_index([("book_id", ASCENDING), ("rating", ASCENDING)], name="ix_reviews_book_rating")
    db.reviews.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)], name="ix_reviews_user_created")
