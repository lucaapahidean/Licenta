from app.initial_data import main


def test_main_is_idempotent() -> None:
    # init_db only creates the first superuser when it is missing, so running
    # the initial-data bootstrap twice must not raise.
    main()
    main()
