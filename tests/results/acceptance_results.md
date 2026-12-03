# Acceptance test results (2026-12-03T08:12:36+00:00)

| ID | Status | Tests |
|---|---|---|
| FR-01 | PASS | test_create_user_unique_username_and_email |
| FR-02 | PASS | test_get_profile_by_id_and_username |
| FR-03 | PASS | test_update_profile_and_propagate_display_name |
| FR-04 | PASS | test_delete_user_cascades |
| FR-05 | PASS | test_add_book |
| FR-06 | PASS | test_update_book_propagates_title |
| FR-07 | PASS | test_delete_book_cascades |
| FR-08 | PASS | test_add_to_shelf_and_list_by_status |
| FR-09 | PASS | test_status_change_sets_dates |
| FR-10 | PASS | test_add_to_shelf_and_list_by_status |
| FR-11 | PASS | test_remove_from_shelf |
| FR-12 | PASS | test_progress_capped_by_pages |
| FR-13 | PASS | test_one_review_per_user_and_rating_range |
| FR-14 | PASS | test_review_listing_filters_and_paging |
| FR-15 | PASS | test_review_listing_filters_and_paging |
| FR-16 | PASS | test_rating_summary_and_distribution |
| FR-17 | PASS | test_rating_summary_and_distribution |
| FR-18 | PASS | test_top_rated_books_by_genre |
| FR-19 | PASS | test_shelf_statistics |
| FR-20 | PASS | test_genre_popularity |
| FR-21 | PASS | test_keyword_search |
| FR-22 | PASS | test_also_read |
| FR-23 | PASS | test_one_review_per_user_and_rating_range, test_schema_validation_rejects_invalid_documents |
| FR-24 | PASS | test_events_and_status_history |
| FR-25 | PASS | test_recent_events_across_buckets |
| FR-26 | PASS | test_events_by_type |
| FR-27 | PASS | test_events_in_date_range |
| FR-28 | PASS | test_activity_for_book |
| FR-29 | PASS | test_merged_timeline, test_home_feed_fan_out |
| FR-30 | PASS | test_events_and_status_history |
| FR-31 | PASS | test_daily_counts |
| FR-32 | PASS | test_book_embedded_with_cosine |
| FR-33 | PASS | test_semantic_search |
| FR-34 | PASS | test_semantic_search_filters |
| FR-35 | PASS | test_similar_books |
| FR-36 | PASS | test_recommendations_exclude_shelf |
| FR-37 | PASS | test_review_passage_lifecycle |
| FR-38 | PASS | test_rag_answers_with_sources |
| FR-39 | PASS | test_rag_no_relevant_passages |
| FR-40 | PASS | test_delete_book_removes_vectors |
| FR-41 | PASS | test_follow_unfollow_and_counts, test_connection_path_and_remove_follows, test_service_follow_updates_graph_counters_and_feed |
| FR-42 | PASS | test_likes_edge_keeps_rating_facet, test_service_shelf_rating_and_recommendations |
| FR-43 | PASS | test_shelf_edges_are_exclusive, test_book_node_genres_and_delete_cascade, test_service_shelf_rating_and_recommendations |
| FR-44 | PASS | test_similar_readers_and_recommendations, test_service_shelf_rating_and_recommendations |
| FR-45 | PASS | test_same_ids_across_databases |
| FR-46 | PASS | test_sync_report_and_failure_isolation, test_service_follow_updates_graph_counters_and_feed, test_service_shelf_rating_and_recommendations |
| FR-47 | MANUAL |  |
| FR-48 | MANUAL |  |
| FR-49 | PASS | test_settings_from_environment |
| FR-50 | PASS | test_schema_scripts_are_idempotent |
| FR-51 | PASS | test_zz_seed_loader |
