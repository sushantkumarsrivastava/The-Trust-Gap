# Trust Gap Backend - Complete Guide

This backend does 5 things:
1. Stores mock vehicle history (stands in for RTO/VAHAN, insurance and garage data)
2. Lets users register and log in (buyer or mechanic)
3. Lets a buyer book an inspection
4. Lets a mechanic submit a checklist
5. Generates a report: condition score, odometer-fraud check, 12/24-month cost forecast

---------------------------------------------------------------
## STEP 0 - Install the tools (one time, ~20 minutes)

1. **Python**: download from python.org/downloads (3.10 or newer).
   - Windows: on the first installer screen, TICK "Add python.exe to PATH", then Install.
2. **VS Code**: download from code.visualstudio.com and install it.
3. Check it worked: open a terminal (Windows: search "cmd" or "PowerShell") and type:
       python --version
   You should see something like `Python 3.12.x`. (On Mac/Linux use `python3`.)

---------------------------------------------------------------
## STEP 1 - Put the project in a folder

1. Unzip `trustgap-backend.zip` somewhere easy, e.g. Desktop.
2. Open VS Code -> File -> Open Folder -> choose `trustgap-backend`.
3. Open the terminal inside VS Code: menu Terminal -> New Terminal.
   You should see the folder name in the terminal path. All commands below run here.

You will see 4 files:
- `main.py`          -> database tables + login + all the APIs
- `logic.py`         -> odometer check, score, cost forecast
- `requirements.txt` -> list of libraries to install
- `README.md`        -> this guide

---------------------------------------------------------------
## STEP 2 - Create a virtual environment and install libraries

A virtual environment keeps this project's libraries separate. Type these one by one.

Windows:
    python -m venv venv
    venv\Scripts\activate

(If PowerShell says "running scripts is disabled", run this once and retry the activate line:
    Set-ExecutionPolicy -Scope Process Bypass )

Mac/Linux:
    python3 -m venv venv
    source venv/bin/activate

You should now see `(venv)` at the start of the terminal line. Then:

    pip install -r requirements.txt

---------------------------------------------------------------
## STEP 3 - Run the server

    uvicorn main:app --reload

When you see "Application startup complete", it is running.
- Open http://127.0.0.1:8000        -> shows a small "ok" message
- Open http://127.0.0.1:8000/docs   -> an interactive page listing every API. THIS is your test tool.

The first run automatically creates `trustgap.db` and fills it with 3 demo cars and 2 demo users.
To stop the server: press Ctrl + C in the terminal.
To reset all data: stop the server, delete `trustgap.db`, start again.

---------------------------------------------------------------
## STEP 4 - Test the whole flow in /docs

Demo data:
| Reg number   | Car              | What it demonstrates        |
|--------------|------------------|-----------------------------|
| DL8CAB1234   | 2019 Maruti Swift| clean car                   |
| HR26DK5678   | 2017 Hyundai i20 | ODOMETER ROLLBACK + accident|
| UP16BZ4321   | 2015 Honda City  | FLOOD claim + 4 owners      |

Demo users (password for both: test1234):
- buyer@test.com
- mechanic@test.com

Click an endpoint -> "Try it out" -> fill the box -> "Execute".

A. **See history (no login needed)**
   `GET /vehicles/{reg_no}/history` -> enter `HR26DK5678`.
   Look at `odometer_flags`: the rollback is detected.

B. **Log in as the buyer**
   `POST /auth/login` with body:
       {"email": "buyer@test.com", "password": "test1234"}
   Copy the long `access_token` value from the response.
   Click the green **Authorize** button (top right of the page), paste ONLY the token, Authorize, Close.

C. **Book an inspection**
   `POST /inspections` with body {"reg_no": "HR26DK5678"}.
   Note the `id` in the response (probably 1).

D. **Switch to the mechanic**
   `POST /auth/login` with {"email": "mechanic@test.com", "password": "test1234"}.
   Click Authorize again, Logout, paste the NEW token, Authorize.

E. **Submit the checklist** (mechanic)
   `POST /inspections/1/items` with body:
       {
         "items": [
           {"part": "engine", "rating": 2, "notes": "oil leak"},
           {"part": "brakes", "rating": 4, "notes": ""},
           {"part": "tyres", "rating": 3, "notes": "worn"},
           {"part": "flood_signs", "rating": 5, "notes": "none"}
         ]
       }
   (`GET /checklist` lists the allowed part names. Ratings are 1-5.)

F. **Complete it** (mechanic)
   `POST /inspections/1/complete` -> you get the condition score, risk level, odometer flags,
   score breakdown and the 12/24-month cost forecast.

G. **View the report later** (any logged-in user)
   `GET /vehicles/HR26DK5678/report`

That is your whole backend working.

---------------------------------------------------------------
## STEP 5 - Connect the frontend

Your frontend calls these URLs with `fetch`. Local address: `http://127.0.0.1:8000`.

Login example:
    const res = await fetch("http://127.0.0.1:8000/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password })
    });
    const data = await res.json();      // data.access_token
    // save the token, then send it on protected calls:
    headers: { "Authorization": "Bearer " + token }

CORS is already enabled, so a frontend on another port can call the API.

---------------------------------------------------------------
## Common errors
- `'python' is not recognized` -> reinstall Python and tick "Add to PATH".
- `No module named fastapi` -> the venv is not active. Run the activate command, then `pip install -r requirements.txt`.
- `Address already in use` -> another server is running; stop it with Ctrl+C or use `--port 8001`.
- `401 Invalid or expired token` -> log in again and re-Authorize.
