from flask import Flask, request, make_response
import pickle
import base64
import os

app = Flask(__name__)

@app.route('/')
def index():
    user_data = request.cookies.get('session_data')
    if user_data:
        try:
            # VULNERABILITY: Insecure deserialization of user-provided cookie
            decoded_data = base64.b64decode(user_data)
            user_obj = pickle.loads(decoded_data)
            return f"Welcome back, {user_obj.get('username', 'Guest')}!"
        except Exception as e:
            return "Session corrupted.", 400
    
    # Default safe session
    default_session = base64.b64encode(pickle.dumps({"username": "Guest"})).decode()
    resp = make_response("Welcome! Setting new session.")
    resp.set_cookie('session_data', default_session)
    return resp

if __name__ == '__main__':
    # Running as root inside the container to allow access to /secure/flag.txt via exploit
    app.run(host='0.0.0.0', port=5000)
