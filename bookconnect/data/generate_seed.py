import csv
import json
import random
from pathlib import Path

from .catalog import BOOKS

SEED_DIR = Path(__file__).parent / "seed"

USERS = [
    ("lucia_m", "Lucia Morales", ["Fantasy", "Young Adult"], "es", "Fantasy fan and weekend reader."),
    ("diego_r", "Diego Ramirez", ["Science Fiction", "Technology"], "es", "Engineer who reads sci-fi on the bus."),
    ("sofia_k", "Sofia Kuri", ["Mystery", "Thriller"], "en", "Always guessing the culprit too early."),
    ("marco_t", "Marco Torres", ["Horror", "Gothic"], "es", "I read horror with the lights on."),
    ("valeria_n", "Valeria Navarro", ["Magical Realism", "Literary Fiction"], "es", "Latin American literature enthusiast."),
    ("andres_p", "Andres Perez", ["Non-Fiction", "History"], "es", "Curious about how things came to be."),
    ("camila_h", "Camila Herrera", ["Romance", "Historical Fiction"], "en", "Hopeless romantic with a long to-read list."),
    ("javier_s", "Javier Salinas", ["Dystopian", "Science Fiction"], "es", "Futures that go wrong are my favorite."),
    ("renata_g", "Renata Guzman", ["Classic", "Literary Fiction"], "en", "Rereading classics one decade at a time."),
    ("mateo_l", "Mateo Lara", ["Technology", "Non-Fiction"], "en", "Database nerd and habit builder."),
    ("daniela_c", "Daniela Cruz", ["Fantasy", "Mystery"], "es", "Dragons and detectives, equally."),
    ("pablo_v", "Pablo Vega", ["Thriller", "Horror"], "es", "Night owl who prefers page-turners."),
]

OPENERS = {
    5: ["Absolutely loved it.", "One of my favorite reads this year.", "I could not put it down."],
    4: ["Really enjoyed this one.", "A strong read with a few slow moments.", "Solid and memorable."],
    3: ["It was fine, though it did not fully grab me.", "Mixed feelings about this one.", "Good ideas but uneven."],
    2: ["I struggled to finish it.", "Not what I expected and not for me.", "It let me down."],
    1: ["I could not connect with it at all."],
}

GENRE_LINES = {
    "Fantasy": "The world-building feels rich and lived in, and the magic has real rules.",
    "Science Fiction": "The ideas are big and the science feels thoughtful rather than decorative.",
    "Mystery": "The clues are fairly planted and the ending reframes everything that came before.",
    "Thriller": "The tension never lets up and the twists genuinely surprised me.",
    "Horror": "The dread builds slowly and the atmosphere stayed with me for days.",
    "Magical Realism": "The prose is dreamlike and the strange events are told with total calm.",
    "Classic": "It is easy to see why it is still read; the themes remain relevant.",
    "Dystopian": "The society it imagines is unsettling because it feels close to home.",
    "Romance": "The relationship feels earned and the emotional moments land.",
    "Gothic": "Gloomy settings and creeping unease give it a wonderfully eerie mood.",
    "Non-Fiction": "Clear writing and useful ideas that changed how I think about the topic.",
    "Technology": "Practical, well explained and immediately useful in real projects.",
    "Historical Fiction": "The period details are vivid and the characters feel real.",
    "Memoir": "Honest and moving, with a voice that is hard to forget.",
}

CLOSERS = {
    5: ["Highly recommended.", "I will be rereading it.", "Give it a try."],
    4: ["Worth your time.", "I would recommend it.", "Happy I picked it up."],
    3: ["Maybe worth trying if the premise appeals to you.", "Not bad overall."],
    2: ["I would not pick it up again.", "Probably better for a different reader."],
    1: ["Not for me."],
}


def _weighted_rating(rng, affinity):
    if affinity:
        return rng.choices([5, 4, 3, 2], [40, 40, 15, 5])[0]
    return rng.choices([5, 4, 3, 2, 1], [5, 30, 35, 20, 10])[0]


def build_seed(seed=2026):
    rng = random.Random(seed)
    users = []
    for index, (username, display, genres, language, bio) in enumerate(USERS, start=1):
        users.append(
            {
                "_id": f"usr_{index:03d}",
                "username": username,
                "email": f"{username.replace('_', '.')}@example.com",
                "display_name": display,
                "bio": bio,
                "favorite_genres": genres,
                "preferences": {"language": language, "theme": rng.choice(["light", "dark"])},
                "created_days_ago": rng.randint(80, 140),
            }
        )

    books = []
    for index, (title, authors, genres, year, pages, description) in enumerate(BOOKS, start=1):
        books.append(
            {
                "_id": f"bk_{index:03d}",
                "title": title,
                "authors": authors,
                "genres": genres,
                "published_year": year,
                "page_count": pages,
                "description": description,
                "tags": [g.lower().replace(" ", "-") for g in genres],
            }
        )

    reading_lists = []
    reviews = []
    for user in users:
        favorites = set(user["favorite_genres"])
        weights = [4 if favorites & set(b["genres"]) else 1 for b in books]
        chosen = []
        pool = list(range(len(books)))
        pool_weights = list(weights)
        for _ in range(rng.randint(9, 13)):
            pick = rng.choices(pool, pool_weights)[0]
            position = pool.index(pick)
            pool.pop(position)
            pool_weights.pop(position)
            chosen.append(books[pick])
        for book in chosen:
            status = rng.choices(["read", "currently_reading", "want_to_read"], [55, 15, 30])[0]
            added = rng.randint(12, 75)
            entry = {"user_id": user["_id"], "book_id": book["_id"], "status": status, "added_days_ago": added}
            if status in ("currently_reading", "read"):
                entry["started_days_ago"] = max(added - rng.randint(0, 3), 2)
            if status == "read":
                entry["finished_days_ago"] = max(entry["started_days_ago"] - rng.randint(3, 20), 1)
            reading_lists.append(entry)
            if status == "read" and rng.random() < 0.8:
                affinity = bool(favorites & set(book["genres"]))
                rating = _weighted_rating(rng, affinity)
                text = ""
                if rng.random() < 0.85:
                    genre_line = GENRE_LINES.get(book["genres"][0], "")
                    text = f"{rng.choice(OPENERS[rating])} {genre_line} {rng.choice(CLOSERS[rating])}".replace("  ", " ").strip()
                reviews.append(
                    {
                        "user_id": user["_id"],
                        "book_id": book["_id"],
                        "rating": rating,
                        "text": text,
                        "days_ago": max(entry["finished_days_ago"] - rng.randint(0, 2), 0),
                    }
                )

    follows = []
    for user in users:
        mine = set(user["favorite_genres"])
        candidates = [u for u in users if u["_id"] != user["_id"]]
        candidate_weights = [3 if mine & set(u["favorite_genres"]) else 1 for u in candidates]
        targets = []
        for _ in range(rng.randint(3, 5)):
            pick = rng.choices(range(len(candidates)), candidate_weights)[0]
            targets.append(candidates[pick])
            candidates.pop(pick)
            candidate_weights.pop(pick)
        for target in targets:
            follows.append({"follower_id": user["_id"], "followee_id": target["_id"], "days_ago": rng.randint(1, 60)})

    return {"users": users, "books": books, "reading_lists": reading_lists, "reviews": reviews, "follows": follows}


def write_seed(seed=2026):
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    data = build_seed(seed)
    for name in ("users", "books", "reading_lists", "reviews"):
        with open(SEED_DIR / f"{name}.json", "w", encoding="utf-8") as handle:
            json.dump(data[name], handle, indent=2, ensure_ascii=False)
    with open(SEED_DIR / "follows.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["follower_id", "followee_id", "days_ago"])
        writer.writeheader()
        writer.writerows(data["follows"])
    with open(SEED_DIR / "likes.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["user_id", "book_id", "rating"])
        for review in data["reviews"]:
            if review["rating"] >= 4:
                writer.writerow([review["user_id"], review["book_id"], review["rating"]])
    with open(SEED_DIR / "has_read.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["user_id", "book_id"])
        for entry in data["reading_lists"]:
            if entry["status"] == "read":
                writer.writerow([entry["user_id"], entry["book_id"]])
    return data


def load_seed():
    data = {}
    for name in ("users", "books", "reading_lists", "reviews"):
        with open(SEED_DIR / f"{name}.json", encoding="utf-8") as handle:
            data[name] = json.load(handle)
    with open(SEED_DIR / "follows.csv", newline="", encoding="utf-8") as handle:
        data["follows"] = [
            {"follower_id": r["follower_id"], "followee_id": r["followee_id"], "days_ago": int(r["days_ago"])}
            for r in csv.DictReader(handle)
        ]
    return data


if __name__ == "__main__":
    result = write_seed()
    print({key: len(value) for key, value in result.items()})
