import argparse
import re
import sys

from ..repositories.cassandra_repo import EVENT_TYPES


def resolve_user(service, ref):
    user = service.mongo.get_user(ref) if ref.startswith("usr_") else service.mongo.get_user_by_username(ref)
    if not user:
        raise SystemExit(f"User not found: {ref}")
    return user


def resolve_book(service, ref):
    book = service.mongo.get_book(ref)
    if not book:
        book = service.mongo.books.find_one({"title": {"$regex": f"^{re.escape(ref)}$", "$options": "i"}})
    if not book:
        raise SystemExit(f"Book not found: {ref}")
    return book


def show_books(rows):
    for row in rows:
        summary = row.get("rating_summary") or {}
        print(f"{row['book_id']}  {row['title']} ({row['year']})  sim={row['similarity']:.2f}  avg={summary.get('avg', 0)} ({summary.get('count', 0)})")


def show_events(events):
    for event in events:
        who = event.get("user_id", "")
        print(f"{event['event_time']:%Y-%m-%d %H:%M}  {who}  {event['description']}")


def build_parser():
    parser = argparse.ArgumentParser(prog="bookconnect")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("health")
    sub.add_parser("users")
    p = sub.add_parser("create-user")
    p.add_argument("username")
    p.add_argument("email")
    p.add_argument("display_name")
    p.add_argument("--genres", default="")
    p = sub.add_parser("add-book")
    p.add_argument("title")
    p.add_argument("--authors", required=True)
    p.add_argument("--genres", required=True)
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--pages", type=int, required=True)
    p.add_argument("--description", required=True)
    p = sub.add_parser("shelf")
    p.add_argument("user")
    p.add_argument("--status", choices=["want_to_read", "currently_reading", "read"])
    p = sub.add_parser("add")
    p.add_argument("user")
    p.add_argument("book")
    p.add_argument("status", choices=["want_to_read", "currently_reading", "read"])
    p = sub.add_parser("remove")
    p.add_argument("user")
    p.add_argument("book")
    p = sub.add_parser("rate")
    p.add_argument("user")
    p.add_argument("book")
    p.add_argument("rating", type=int)
    p.add_argument("--text", default="")
    p = sub.add_parser("reviews")
    p.add_argument("book")
    p.add_argument("--min-rating", type=int)
    p = sub.add_parser("follow")
    p.add_argument("user")
    p.add_argument("target")
    p = sub.add_parser("timeline")
    p.add_argument("user")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--type", choices=EVENT_TYPES)
    p = sub.add_parser("feed")
    p.add_argument("user")
    p = sub.add_parser("history")
    p.add_argument("user")
    p.add_argument("book")
    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--genre")
    p.add_argument("--from-year", type=int)
    p.add_argument("--to-year", type=int)
    p.add_argument("-n", type=int, default=5)
    p = sub.add_parser("similar")
    p.add_argument("book")
    p = sub.add_parser("recommend")
    p.add_argument("user")
    p = sub.add_parser("ask")
    p.add_argument("question")
    p = sub.add_parser("stats")
    p.add_argument("user")
    p = sub.add_parser("top")
    p.add_argument("--genre")
    return parser


def run(args, service):
    cmd = args.command
    if cmd == "users":
        for u in service.mongo.list_users():
            print(f"{u['_id']}  @{u['username']}  {u['display_name']}  read={u['stats']['books_read']}")
    elif cmd == "create-user":
        genres = [g.strip() for g in args.genres.split(",") if g.strip()]
        result = service.create_user(args.username, args.email, args.display_name, favorite_genres=genres)
        print("created", result["user"]["_id"], result["sync"])
    elif cmd == "add-book":
        result = service.add_book(
            args.title, [a.strip() for a in args.authors.split(",")], [g.strip() for g in args.genres.split(",")],
            args.description, args.year, args.pages,
        )
        print("created", result["book"]["_id"], result["sync"])
    elif cmd == "shelf":
        user = resolve_user(service, args.user)
        for e in service.get_list(user["_id"], args.status):
            print(f"{e['status']:<18} {e['book_id']}  {e['book']['title']}  ({e.get('progress_pages', 0)} pages)")
    elif cmd == "add":
        user, book = resolve_user(service, args.user), resolve_book(service, args.book)
        print(service.add_to_list(user["_id"], book["_id"], args.status)["sync"])
    elif cmd == "remove":
        user, book = resolve_user(service, args.user), resolve_book(service, args.book)
        print(service.remove_from_list(user["_id"], book["_id"]))
    elif cmd == "rate":
        user, book = resolve_user(service, args.user), resolve_book(service, args.book)
        result = service.rate_and_review(user["_id"], book["_id"], args.rating, args.text)
        print(result["rating_summary"], result["sync"])
    elif cmd == "reviews":
        book = resolve_book(service, args.book)
        for r in service.reviews_for_book(book["_id"], min_rating=args.min_rating):
            print(f"{r['rating']}/5  @{r['user']['username']}  {r['text']}")
    elif cmd == "follow":
        user, target = resolve_user(service, args.user), resolve_user(service, args.target)
        print(service.follow(user["_id"], target["_id"]))
    elif cmd == "timeline":
        user = resolve_user(service, args.user)
        if args.type:
            show_events(service.cassandra.activity_by_type(user["_id"], args.type, args.limit))
        else:
            show_events(service.timeline(user["_id"], args.limit))
    elif cmd == "feed":
        user = resolve_user(service, args.user)
        result = service.following_timeline(user["_id"])
        if not result["available"]:
            print("The followed-readers feed needs the Dgraph integration (DGRAPH_ENABLED=true).")
        show_events(result["events"])
    elif cmd == "history":
        user, book = resolve_user(service, args.user), resolve_book(service, args.book)
        for h in service.cassandra.status_history(user["_id"], book["_id"]):
            print(f"{h['changed_at']:%Y-%m-%d %H:%M}  {h['from_status']} -> {h['to_status']}")
    elif cmd == "search":
        rows = service.search_books(args.query, args.n, args.genre, args.from_year, args.to_year)
        if not rows:
            print("No books are similar enough to that description.")
        show_books(rows)
    elif cmd == "similar":
        show_books(service.similar_books(resolve_book(service, args.book)["_id"]))
    elif cmd == "recommend":
        show_books(service.recommendations(resolve_user(service, args.user)["_id"]))
    elif cmd == "ask":
        result = service.ask(args.question)
        print(result.answer)
        for s in result.sources:
            print(f"  [{s['n']}] {s['label']}  (distance {s['distance']})")
    elif cmd == "stats":
        print(service.shelf_stats(resolve_user(service, args.user)["_id"]))
    elif cmd == "top":
        for row in service.mongo.top_rated_books(args.genre, 1, 10):
            print(f"{row['avg']}  ({row['count']})  {row['title']}")


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "health":
        from .. import connections

        for name, state in connections.health_check().items():
            print(f"{name}: {state}")
        return 0
    from ..services.app_service import build_service

    run(args, build_service())
    return 0


if __name__ == "__main__":
    sys.exit(main())
