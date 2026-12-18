# RuralBusConnect

RuralBusConnect is a rural transportation management project developed to improve bus connectivity between villages. The idea behind this project is to help people find available buses, check travel timings and receive journey updates without depending on traditional enquiry methods.

The project includes a web application and an Android application, with separate dashboards for passengers, drivers and administrators.

## Project Objective

Many rural areas have limited public transport facilities. RuralBusConnect aims to make short-distance village travel easier by providing a common platform for managing bus services and sharing travel information.

## Features

### Passenger
- Search for buses without creating an account.
- Check bus routes, timings and intermediate village stops.
- View journey status and driver-reported stop updates.
- Access live bus location when GPS sharing is available.
- Save favourite routes.
- Receive service notifications.
- Maintain travel history.

### Driver
- View assigned buses, routes and schedules.
- Manage daily duty and attendance.
- Start, complete or interrupt journeys.
- Record arrival and departure at intermediate stops.
- Share GPS location during active journeys.
- Report vehicle problems and request leave.

### Administrator
- Manage villages, routes and intermediate stops.
- Manage buses, drivers and passenger accounts.
- Assign buses and drivers to routes.
- Create and manage bus schedules.
- Monitor active journeys and fleet locations.
- Manage vehicle complaints and maintenance.
- Review driver attendance and leave requests.
- Cancel and restore daily bus services.
- View administrative activity logs.

## Technologies Used

- Python
- Flask
- SQLite
- HTML
- CSS
- JavaScript
- Capacitor
- Android SDK
- Git and GitHub

## Security Features

- Role-based access control.
- Password hashing.
- CSRF protection.
- Login and registration rate limiting.
- Environment-based secret key configuration.
- Input validation.
- Database integrity constraints.
- Vehicle safety restrictions.

## Project Structure

    RuralBusConnect/
    |-- android/
    |-- static/
    |-- templates/
    |-- www/
    |-- app.py
    |-- create_admin.py
    |-- requirements.txt
    |-- package.json
    |-- package-lock.json
    |-- capacitor.config.example.json
    |-- .env.example
    |-- .gitignore
    |-- README.md

## Running the Website Locally

### 1. Install Python dependencies

    python -m pip install -r requirements.txt

### 2. Configure environment variables

Copy .env.example to .env.

Generate a secret key using:

    python -c "import secrets; print(secrets.token_hex(32))"

Add the generated value to SECRET_KEY in the .env file.

### 3. Initialize the database

    python -c "import app"

### 4. Create an administrator account

    python create_admin.py

### 5. Start the application

    python -m flask --app app run --host=127.0.0.1 --port=5000

Open the following address in your browser:

    http://127.0.0.1:5000

Use the administrator dashboard to configure villages, routes, buses, drivers and schedules.

## Building the Android Application

Requirements:

- Node.js and npm
- Java Development Kit 21
- Android Studio and Android SDK

Install Node.js dependencies:

    npm ci

Copy capacitor.config.example.json to capacitor.config.json and configure the backend server URL.

Use a trusted HTTPS backend for deployment.

Synchronize the Android project:

    npx cap sync android

Build the debug APK on Windows:

    cd android
    .\gradlew.bat assembleDebug

The generated APK will be available in:

    android/app/build/outputs/apk/debug/

## Testing and Current Status

The website backend has undergone local functional testing, including authentication, route management, journey tracking, database validation and simulated GPS updates.

The Android debug APK has been built successfully and its signature has been verified. Real-device Android testing is pending.

The project is currently a development-stage MVP. It is not connected to an official transport operator, and bus information must be configured by the administrator.

## Future Improvements

- Secure online deployment.
- Real-device Android testing.
- Improved location tracking and arrival estimates.
- Multilingual support.
- Offline travel information.
- Expansion to more rural areas.

## Developer

Parne Maitreya

B.Tech - Computer Science and Engineering (AI & ML)

RuralBusConnect was developed as a personal learning project focused on solving a practical rural transportation problem.
