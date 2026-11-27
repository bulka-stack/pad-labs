from .app import create_app

app = create_app(wait_for_db=60, start_background=True).flask
