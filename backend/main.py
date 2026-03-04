import logging
import os
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from fetchers import gfs_fetcher, ecmwf_fetcher, icon_fetcher
from processor import extract_profile, generate_temperature_overlay, _generate_dummy_sounding

# Initialize FastAPI App
app = FastAPI(title="Interactive Skew-T API")

# Enable CORS (adjustable for production)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/health")
async def health_check():
    return {"status": "ok", "message": "API is running"}

@app.get("/api/metadata")
async def get_metadata(model: str):
    try:
        if model == "gfs":
            runs = await gfs_fetcher.get_available_runs()
            fhs = gfs_fetcher.get_forecast_hours()
        elif model == "ecmwf":
            runs = await ecmwf_fetcher.get_available_runs()
            fhs = ecmwf_fetcher.get_forecast_hours()
        else:
            raise HTTPException(status_code=400, detail="Unknown model requested")

        return {
            "model": model,
            "initial_times": runs,
            "forecast_hours": fhs
        }
    except Exception as e:
        print(f"Error fetching metadata: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/map_layer")
async def get_map_layer(model: str, init_time: str, forecast_hour: int = 0):
    try:
        date_str = init_time[:8]
        hour_str = init_time[8:]
        
        if model == "gfs":
            grib_file = await gfs_fetcher.fetch_map_layer_grib(date_str, hour_str, forecast_hour)
        elif model == "ecmwf":
            grib_file = await ecmwf_fetcher.fetch_map_layer_grib(date_str, hour_str, forecast_hour)
        else:
            raise HTTPException(status_code=400, detail="Unknown model requested")
            
        img_path = generate_temperature_overlay(grib_file)
        if not img_path or not os.path.exists(img_path):
            raise HTTPException(status_code=500, detail="Failed to generate map overlay image.")
            
        return FileResponse(img_path, media_type="image/png")
        
    except Exception as e:
        print(f"Error serving map layer: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/sounding")
async def get_sounding(lat: float, lon: float, model: str, init_time: str, forecast_hour: int = 0):
    try:
        # init_time is expected in the format "YYYYMMDDHH"
        date_str = init_time[:8]
        hour_str = init_time[8:]

        if model == "gfs":
            grib_file = await gfs_fetcher.fetch_sounding_grib(date_str, hour_str, forecast_hour=forecast_hour)
        elif model == "ecmwf":
            grib_file = await ecmwf_fetcher.fetch_sounding_grib(date_str, hour_str, forecast_hour=forecast_hour)
        else:
            raise HTTPException(status_code=400, detail="Unknown model requested")

        # Process the GRIB using our xarray+SHARPy wrapper
        json_data = extract_profile(grib_file, lat, lon)

        # Cleanup tmp file optionally, left for caching here
        # os.remove(grib_file)

        json_data["status"] = "success"
        json_data["lat"] = lat
        json_data["lon"] = lon
        return json_data

    except Exception as e:
        print(f"Error serving sounding: {e}")
        # In case AWS or the GRIB index parsing fails (common w/ shifting AWS data dates)
        # Return the dummy sounding so the frontend visualization can still be tested/shown
        dummy = _generate_dummy_sounding()
        dummy["status"] = "error_fallback_used"
        dummy["error_message"] = str(e)
        return dummy

# Mount frontend static files
# In a real cPanel standalone environment Apache might serve this, 
# but for local dev this is useful.
app.mount("/", StaticFiles(directory="../frontend", html=True), name="frontend")
