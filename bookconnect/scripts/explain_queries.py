import json

from .. import connections
from ..repositories.mongo_repo import MongoRepo


def run():
    db = connections.mongo_db()
    repo = MongoRepo(db)
    user = db.users.find_one()
    book = db.books.find_one()
    if not user or not book:
        raise SystemExit("Load the data first: python -m bookconnect.data.load_all")
    uid, bid = user["_id"], book["_id"]

    finds = {
        "Books in a user's Currently Reading list": {
            "find": "reading_lists",
            "filter": {"user_id": uid, "status": "currently_reading"},
            "sort": {"updated_at": -1},
        },
        "Latest reviews of a book": {
            "find": "reviews",
            "filter": {"book_id": bid},
            "sort": {"created_at": -1},
            "limit": 20,
        },
        "Reviews of a book with rating >= 4": {
            "find": "reviews",
            "filter": {"book_id": bid, "rating": {"$gte": 4}},
        },
        "User by username": {"find": "users", "filter": {"username": user["username"]}},
        "Books by genre sorted by average rating": {
            "find": "books",
            "filter": {"genres": "Fantasy"},
            "sort": {"rating_summary.avg": -1},
        },
        "Keyword search over title, authors and description": {
            "find": "books",
            "filter": {"$text": {"$search": "detective village"}},
        },
    }
    aggregations = {
        "Rating distribution of a book": ("reviews", repo.rating_distribution_pipeline(bid)),
        "Top rated books (all genres)": ("books", repo.top_rated_pipeline(None, 1, 10)),
        "Top rated books (Mystery)": ("books", repo.top_rated_pipeline("Mystery", 1, 10)),
        "Genre popularity": ("reading_lists", repo.genre_popularity_pipeline(10)),
        "User shelf statistics ($facet)": ("reading_lists", repo.user_shelf_pipeline(uid)),
        "Readers who finished a book also read": ("reading_lists", repo.also_read_pipeline(bid, 5)),
    }

    report = {}
    for label, command in finds.items():
        with_index = repo.explain(command)
        without = repo.explain({**command, "hint": {"$natural": 1}}) if "$text" not in json.dumps(command) else None
        report[label] = {"with_index": with_index, "collection_scan": without}
        print(f"\n{label}")
        print("  indexed :", with_index)
        if without:
            print("  no index:", without)
    for label, (collection, pipeline) in aggregations.items():
        result = repo.explain({"aggregate": collection, "pipeline": pipeline, "cursor": {}})
        report[label] = {"with_index": result}
        print(f"\n{label}\n  {result}")

    with open("tests/results/mongo_explain.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, default=str)
    print("\nSaved tests/results/mongo_explain.json")


if __name__ == "__main__":
    run()
