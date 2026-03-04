# Interactive Skew-T Map

A web-based meteorological application that allows users to interactively extract and analyze vertical atmospheric profiles (soundings) from global forecast models. By simply clicking on a map, the application downloads high-resolution forecast data on-the-fly and generates detailed Skew-T log-P diagrams, complete with hodographs and computed thermodynamic parameters.

## Features

*   **Interactive Map**: An intuitive Leaflet-based map interface. Click anywhere on the globe to generate a sounding for that location.
*   **Multiple Forecast Models**:
    *   **NOAA GFS** (Global Forecast System) - 0.25° resolution
    *   **ECMWF HRES** (High-Resolution forecast) - 0.25° resolution via OpenData
*   **Dynamic Skew-T Diagrams**: Real-time rendering of temperature, dewpoint, and wind profiles using D3.js and a customized `skewt.js` library.
*   **Advanced Hodographs**: Includes dynamic wind barbs supporting jet-stream level winds.
*   **Thermodynamic & Kinematic Analysis**: Automatically computes key severe weather parameters using a Python integration of the SHARPy library:
    *   SBCAPE & SBCIN (Surface-Based)
    *   MUCAPE & MUCIN (Most Unstable)
    *   LCL & LFC Heights
    *   Effective Bulk Wind Shear
    *   Storm Relative Helicity (SRH 0-1 km)
*   **Map Overlays**: View the 2-meter temperature field for the selected model and forecast hour overlaid directly on the interactive map to aid in analysis.
*   **Time-Series Navigation**: Easily toggle between available model initialization times and step through forecast hours securely with +1/-1 quick navigation.
*   **Data Efficiency**: Utilizes GRIB index files and HTTP byte-range requests to download *only* the specific data chunks necessary for the requested point, dramatically reducing bandwidth and processing time compared to downloading full global grids.

## Architecture

The application uses a decoupled client-server architecture:

### Frontend
*   Vanilla HTML/CSS/JavaScript.
*   **Leaflet.js**: For interactive map rendering.
*   **D3.js (v3)** & **dfelix/skewt-js**: For rendering the SVG-based Skew-T diagrams and wind barbs.

### Backend
*   **Python (FastAPI)**: Provides a high-performance asynchronous API for the frontend.
*   **xarray & cfgrib**: Used for memory-efficient parsing and interpolation of GRIB2 data.
*   **aiohttp**: For asynchronous, non-blocking fetching of model data from AWS S3.
*   **SHARPy**: Python port of the Storm Slicer / SHARP routines used for complex thermodynamic parcel lifting and kinematic calculations.
*   **MetPy**: Used for foundational meteorological calculations (e.g., relative humidity to dewpoint conversion).

## Installation & Setup

### Prerequisites
*   Python 3.9+
*   Node.js (Optional, if you wish to use a different local server for the frontend, but Python's `http.server` works fine).
*   **eccodes**: The underlying C library required by `cfgrib` to decode GRIB files. 
    *   *macOS*: `brew install eccodes`
    *   *Ubuntu/Debian*: `sudo apt-get install libeccodes-dev`

### Environment Setup

1.  **Clone the repository**:
    ```bash
    git clone https://github.com/yourusername/skewt-interactive.git
    cd skewt-interactive
    ```

2.  **Create a Python Virtual Environment** (Recommended):
    ```bash
    python -m venv venv
    source venv/bin/activate  # On Windows: venv\Scripts\activate
    ```

3.  **Install Backend Dependencies**:
    Create a `requirements.txt` if needed, or install exactly:
    ```bash
    pip install fastapi uvicorn xarray cfgrib aiohttp metpy SHARPy netCDF4 matplotlib numpy
    ```

## Running the Application

Because this is a decoupled application, you need to run both the FastAPI backend and serve the static frontend files.

### 1. Start the Backend API (FastAPI)
Open a terminal, navigate to the `backend` directory, and run the Uvicorn server:
```bash
cd backend
uvicorn main:app --reload --port 8000
```
*The API will be available at `http://localhost:8000`.*

### 2. Serve the Frontend
Open a new terminal window, navigate to the `frontend` directory, and start a simple web server:
```bash
cd frontend
python -m http.server 8080
```

### 3. Open the App
Navigate to `http://localhost:8080` in your web browser. 

## Usage Note on S3 Data

The backend dynamically fetches model data from publicly available AWS S3 buckets (e.g., the NOAA Open Data Dissemination program and ECMWF OpenData). 

Because the backend performs localized byte-range requests based on `.index` files, the application is highly efficient. However, if you make too many rapid requests across different forecast hours simultaneously, you may occasionally encounter temporary AWS S3 throttling (HTTP 503 errors). The backend utilizes a concurrency semaphore to mitigate this.

## Acknowledgments
*   Powered by the [NOAA Open Data Dissemination (NODD)](https://www.noaa.gov/information-technology/open-data-dissemination) Program and [ECMWF OpenData](https://www.ecmwf.int/en/forecasts/datasets/open-data).
*   Uses [SHARPy](https://github.com/sharpy-project/sharpy) for thermodynamic modeling.
*   Frontend Skew-T visualization built upon [dfelix/skewt-js](https://github.com/dfelix/skewt-js).
