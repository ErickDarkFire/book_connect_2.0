from datetime import date, datetime, time, timezone

import streamlit as st

from bookconnect import connections
from bookconnect.repositories.cassandra_repo import EVENT_TYPES
from bookconnect.services.app_service import build_service

st.set_page_config(page_title="BookConnect", page_icon="📚", layout="wide")


@st.cache_resource(show_spinner="Connecting to the databases...")
def get_service():
    return build_service()


service = get_service()
STATUS_LABELS = {"want_to_read": "Want to Read", "currently_reading": "Currently Reading", "read": "Read"}


def show_event_rows(events, show_user=False):
    if not events:
        st.info("No activity yet.")
    for e in events:
        prefix = f"**{e['user_id']}** " if show_user and e.get("user_id") else ""
        st.write(f"`{e['event_time']:%Y-%m-%d %H:%M}`  {prefix}{e['description']}")


def show_book_cards(rows, key):
    if not rows:
        st.warning("No books are similar enough to that description.")
        return
    for row in rows:
        summary = row.get("rating_summary") or {}
        with st.container(border=True):
            st.markdown(f"**{row['title']}** ({row['year']}) - {', '.join(row['authors'])}")
            st.caption(f"{', '.join(row['genres'])} | similarity {row['similarity']:.2f} | avg {summary.get('avg', 0)} from {summary.get('count', 0)} ratings")
            if st.button("Add to Want to Read", key=f"{key}-{row['book_id']}"):
                result = service.add_to_list(user["_id"], row["book_id"], "want_to_read")
                st.success(f"Added. Sync: {result['sync']}")


users = service.mongo.list_users()
with st.sidebar:
    st.title("📚 BookConnect")
    labels = {f"@{u['username']} - {u['display_name']}": u for u in users}
    choice = st.selectbox("Signed in as", list(labels)) if labels else None
    page = st.radio(
        "Section",
        ["Bookshelf", "Discover", "Book details", "Timeline", "Ask the catalog", "Statistics", "Admin"],
    )
    for name, state in connections.health_check().items():
        st.caption(f"{name}: {state}")

if not choice:
    st.warning("There are no users yet. Create one in the Admin section or run the data loader.")
    st.stop()
user = labels[choice]
books = service.mongo.list_books(limit=200)
book_labels = {f"{b['title']} ({b['published_year']})": b for b in books}

if page == "Bookshelf":
    st.header("My bookshelf")
    tabs = st.tabs(list(STATUS_LABELS.values()))
    for tab, status in zip(tabs, STATUS_LABELS):
        with tab:
            entries = service.get_list(user["_id"], status)
            if not entries:
                st.info("Nothing here yet.")
            for entry in entries:
                with st.container(border=True):
                    st.markdown(f"**{entry['book']['title']}** - {', '.join(entry['book']['authors'])}")
                    cols = st.columns(4)
                    new_status = cols[0].selectbox(
                        "Move to", list(STATUS_LABELS), index=list(STATUS_LABELS).index(status),
                        format_func=STATUS_LABELS.get, key=f"mv-{status}-{entry['book_id']}",
                    )
                    if cols[1].button("Move", key=f"mvb-{status}-{entry['book_id']}") and new_status != status:
                        service.add_to_list(user["_id"], entry["book_id"], new_status)
                        st.rerun()
                    if cols[2].button("Remove", key=f"rm-{status}-{entry['book_id']}"):
                        service.remove_from_list(user["_id"], entry["book_id"])
                        st.rerun()
                    if status == "currently_reading":
                        pages = cols[3].number_input("Page", 0, 5000, int(entry.get("progress_pages", 0)), key=f"pg-{entry['book_id']}")
                        if cols[3].button("Save page", key=f"pgb-{entry['book_id']}"):
                            service.update_progress(user["_id"], entry["book_id"], pages)
                            st.rerun()
    st.subheader("Add a book")
    pick = st.selectbox("Book", list(book_labels), key="add-pick")
    target = st.selectbox("List", list(STATUS_LABELS), format_func=STATUS_LABELS.get, key="add-list")
    if st.button("Add to my shelf"):
        result = service.add_to_list(user["_id"], book_labels[pick]["_id"], target)
        st.success(f"Saved. Sync: {result['sync']}")
        st.rerun()

elif page == "Discover":
    st.header("Discover books")
    st.subheader("Search by meaning")
    query = st.text_input("Describe what you want to read", placeholder="a mystery with an unexpected ending")
    c1, c2, c3 = st.columns(3)
    genre = c1.selectbox("Genre", [""] + sorted({g for b in books for g in b["genres"]}))
    year_from = c2.number_input("Published from", 0, 2100, 0)
    year_to = c3.number_input("Published until", 0, 2100, 2100)
    if st.button("Search") and query:
        rows = service.search_books(query, 6, genre or None, year_from or None, year_to if year_to < 2100 else None)
        show_book_cards(rows, "search")
    st.subheader("Recommended for me")
    show_book_cards(service.recommendations(user["_id"], 5), "rec")
    st.subheader("Keyword search (MongoDB text index)")
    keyword = st.text_input("Title, author or keyword")
    if keyword:
        for b in service.mongo.search_text(keyword, 8):
            st.write(f"**{b['title']}** - {', '.join(b['authors'])}")

elif page == "Book details":
    st.header("Book details")
    pick = st.selectbox("Book", list(book_labels))
    book = book_labels[pick]
    summary = book.get("rating_summary", {})
    st.subheader(book["title"])
    st.caption(f"{', '.join(book['authors'])} | {', '.join(book['genres'])} | {book['published_year']} | {book['page_count']} pages")
    st.write(book["description"])
    st.metric("Average rating", summary.get("avg", 0), f"{summary.get('count', 0)} ratings")
    st.bar_chart(service.mongo.rating_distribution(book["_id"]))
    st.subheader("Rate and review")
    rating = st.slider("Rating", 1, 5, 4)
    text = st.text_area("Review (optional)")
    if st.button("Submit review"):
        result = service.rate_and_review(user["_id"], book["_id"], rating, text)
        st.success(f"Saved. Sync: {result['sync']}")
        st.rerun()
    st.subheader("Reviews")
    min_rating = st.selectbox("Minimum rating", [1, 2, 3, 4, 5])
    for r in service.reviews_for_book(book["_id"], 20, 0, min_rating):
        st.write(f"**{r['rating']}/5** @{r['user']['username']}: {r['text']}")
    st.subheader("Similar books")
    show_book_cards(service.similar_books(book["_id"], 4), "sim")
    st.subheader("Readers who finished this also read")
    for row in service.mongo.also_read(book["_id"], 5):
        st.write(f"{row['title']} ({row['readers']} readers)")
    st.subheader("Recent activity on this book")
    show_event_rows(service.cassandra.activity_for_book(book["_id"], 10), show_user=True)
    st.subheader("My status history for this book")
    for h in service.cassandra.status_history(user["_id"], book["_id"]):
        st.write(f"`{h['changed_at']:%Y-%m-%d %H:%M}` {h['from_status']} -> {h['to_status']}")

elif page == "Timeline":
    st.header("Activity timeline")
    mine, followed, by_type, by_date, daily = st.tabs(["My activity", "Readers I follow", "By type", "By date range", "Daily counts"])
    with mine:
        show_event_rows(service.timeline(user["_id"], 20))
    with followed:
        feed = service.following_timeline(user["_id"], 20)
        if not feed["available"]:
            st.info("This feed needs the Dgraph integration (DGRAPH_ENABLED=true).")
        show_event_rows(feed["events"], show_user=True)
        others = {f"@{u['username']}": u for u in users if u["_id"] != user["_id"]}
        who = st.selectbox("Follow a reader", list(others))
        if st.button("Follow"):
            st.write(service.follow(user["_id"], others[who]["_id"]))
    with by_type:
        kind = st.selectbox("Event type", EVENT_TYPES)
        show_event_rows(service.cassandra.activity_by_type(user["_id"], kind, 20))
    with by_date:
        start = st.date_input("From", date.today().replace(day=1))
        end = st.date_input("To", date.today())
        start_dt = datetime.combine(start, time.min, tzinfo=timezone.utc)
        end_dt = datetime.combine(end, time.max, tzinfo=timezone.utc)
        show_event_rows(service.cassandra.activity_between(user["_id"], start_dt, end_dt))
    with daily:
        counts = service.cassandra.counts_last_days(7)
        st.dataframe([{"day": day, **values} for day, values in counts.items()])

elif page == "Ask the catalog":
    st.header("Ask the catalog")
    question = st.text_input("Ask about books or what readers say", placeholder="Which books have a gloomy, eerie atmosphere?")
    if st.button("Ask") and question:
        result = service.ask(question)
        st.write(result.answer)
        for s in result.sources:
            with st.expander(f"[{s['n']}] {s['label']} (distance {s['distance']})"):
                st.write(s["text"])

elif page == "Statistics":
    st.header("Statistics")
    stats = service.shelf_stats(user["_id"])
    st.subheader("My shelf")
    cols = st.columns(4)
    for col, status in zip(cols, STATUS_LABELS):
        col.metric(STATUS_LABELS[status], stats["by_status"][status])
    cols[3].metric("Pages read", stats["pages_read"])
    st.write("Top genres:", ", ".join(f"{g['genre']} ({g['count']})" for g in stats["top_genres"]) or "none")
    st.subheader("Top rated books")
    genre = st.selectbox("Genre filter", [""] + sorted({g for b in books for g in b["genres"]}), key="top-genre")
    st.dataframe(service.mongo.top_rated_books(genre or None, 1, 10))
    st.subheader("Genre popularity")
    st.dataframe(service.mongo.genre_popularity(10))

elif page == "Admin":
    st.header("Admin")
    st.subheader("Create user")
    with st.form("new-user"):
        username = st.text_input("Username")
        email = st.text_input("Email")
        display = st.text_input("Display name")
        genres = st.text_input("Favorite genres (comma separated)")
        if st.form_submit_button("Create"):
            try:
                result = service.create_user(username, email, display, favorite_genres=[g.strip() for g in genres.split(",") if g.strip()])
                st.success(f"Created {result['user']['_id']}")
            except ValueError as exc:
                st.error(str(exc))
    st.subheader("Add book to the catalog")
    with st.form("new-book"):
        title = st.text_input("Title")
        authors = st.text_input("Authors (comma separated)")
        book_genres = st.text_input("Genres (comma separated)")
        year = st.number_input("Year", -3000, 2100, 2020)
        pages = st.number_input("Pages", 1, 5000, 300)
        description = st.text_area("Description")
        if st.form_submit_button("Add"):
            try:
                result = service.add_book(
                    title, [a.strip() for a in authors.split(",")], [g.strip() for g in book_genres.split(",")],
                    description, int(year), int(pages),
                )
                st.success(f"Created {result['book']['_id']}. Sync: {result['sync']}")
            except ValueError as exc:
                st.error(str(exc))
    st.subheader("Edit my profile")
    with st.form("edit-user"):
        bio = st.text_area("Bio", user.get("bio", ""))
        if st.form_submit_button("Save"):
            service.update_user(user["_id"], bio=bio)
            st.success("Profile updated")
