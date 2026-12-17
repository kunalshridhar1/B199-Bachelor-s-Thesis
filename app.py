import os

from dotenv import load_dotenv

from backend.application import create_app


load_dotenv()
app = create_app()

if __name__ == '__main__':
    if not app.config['DEMO']:
        raise SystemExit('Serve app:app with a production WSGI server for a Canvas deployment. See README.md.')
    app.run(host=app.config['BIND_HOST'], port=int(os.getenv('PORT', '3000')), debug=False, use_reloader=False)
