import xarray as xr
import numpy as np
import sharppy
import sharppy.sharptab.profile as profile
import sharppy.sharptab.params as params
import sharppy.sharptab.winds as winds
import sharppy.sharptab.interp as interp
from metpy.units import units
import metpy.calc as mpcalc
import matplotlib
matplotlib.use('Agg') # Headless
import matplotlib.pyplot as plt
import io

def generate_temperature_overlay(grib_file: str):
    """
    Given a local GRIB file path with TMP at 2m, uses xarray/cfgrib to open it,
    plots a colored map of temperature without borders/axes spanning [-180, 180] x [-90, 90],
    and returns absolute path to a saved transparent PNG.
    """
    import tempfile
    import os
    
    try:
        # Load GRIB containing single level 2m temperature
        ds = xr.open_dataset(grib_file, engine='cfgrib')
        
        # Variable name depends on the model's GRIB format, usually 't2m' or '2t'
        var_guesses = ['t2m', '2t', 'TMP_2maboveground', 'UNKNOWN']
        temp_var = None
        for v in var_guesses:
            if v in ds.variables:
                temp_var = v
                break
                
        if not temp_var:
            # Fallback search if exact name differs
            vars_list = list(ds.data_vars)
            if len(vars_list) > 0:
                temp_var = vars_list[0]
            else:
                raise ValueError("No data variables found in GRIB overlay.")

        data = ds[temp_var]
        
        # Convert Kelvin to Celsius if strictly needed, or just plot raw. 
        # Usually Kelvins are default.
        if "units" in data.attrs and data.attrs["units"] == "K":
            data = data - 273.15

        # Normalize longitude if it's 0-360 to -180-180 to match leaflet
        if 'longitude' in ds.coords and ds.longitude.max() > 180:
            data = data.assign_coords(longitude=(((data.longitude + 180) % 360) - 180))
            data = data.sortby('longitude')

        lat = data.latitude.values
        lon = data.longitude.values
        temps = data.values

        # Web Mercator projection bounds limits
        max_lat = 85.05112878
        
        # Clip data to Web Mercator bounds
        valid_lat_mask = (lat >= -max_lat) & (lat <= max_lat)
        lat = lat[valid_lat_mask]
        
        if temps.ndim == 2:
            temps = temps[valid_lat_mask, :]
        elif temps.ndim == 3:
            temps = temps[0, valid_lat_mask, :]

        # Convert latitudes to Web Mercator Y coordinates
        lat_rad = np.radians(lat)
        y_merc = np.log(np.tan(np.pi / 4 + lat_rad / 2)) * (180 / np.pi)

        # Plotting
        # Enforce an exact 1:1 aspect ratio mapping internally, matching a Web Mercator square
        fig, ax = plt.subplots(figsize=(10, 10), dpi=100)
        ax.axis('off') # Remove borders

        # Ensure it plots exactly bounded to the max edge of the projection
        max_y_merc = np.log(np.tan(np.pi / 4 + np.radians(max_lat) / 2)) * (180 / np.pi)
        
        ax.set_xlim(-180, 180)
        ax.set_ylim(-max_y_merc, max_y_merc)

        # Plot contour mesh using the projected Y values
        mesh = ax.pcolormesh(lon, y_merc, temps, cmap='coolwarm', shading='auto', alpha=0.6)

        # Remove whitespace margins
        plt.subplots_adjust(top=1, bottom=0, right=1, left=0, hspace=0, wspace=0)
        ax.margins(0, 0)
        
        tmp_png = os.path.join(tempfile.gettempdir(), "temp_overlay.png")
        plt.savefig(tmp_png, format='png', transparent=True, bbox_inches='tight', pad_inches=0)
        plt.close(fig)
        
        return tmp_png

    except Exception as e:
        print(f"Overlay generation error: {e}")
        return None

def extract_profile(grib_file, lat: float, lon: float):
    """
    Given a local GRIB file path (or list of paths), uses xarray/cfgrib to extract
    the vertical profile. Interpolates nearest neighbor or bilinear.
    """
    # Open dataset.
    try:
        if isinstance(grib_file, list):
            # For ICON multi-files, we need to gather them together by pressure level
            ds = xr.open_mfdataset(grib_file, engine='cfgrib', combine='nested', concat_dim='isobaricInhPa')
        else:
            ds = xr.open_dataset(grib_file, engine='cfgrib', backend_kwargs={'indexpath': '', 'filter_by_keys': {'typeOfLevel': 'isobaricInhPa'}})
    except Exception as e:
        print(f"Error opening struct: {e}")
        # Return dummy data for UI testing if GRIB fails to load
        return _generate_dummy_sounding()

    # Find nearest lat/lon
    # GFS lons are typically 0-360 mapped
    if lon < 0 and ds.longitude.max() > 180:
        lon_search = lon + 360
    else:
        lon_search = lon

    # Select the nearest point
    point_data = ds.sel(latitude=lat, longitude=lon_search, method='nearest')

    # Convert to standard arrays
    # Note: Variable names (t, q, u, v, gh, fi) depend on the exact GRIB structure which can vary by model.
    try:
        pressure_pa = point_data.isobaricInhPa.values * 100 if 'isobaricInhPa' in point_data else point_data.level.values * 100
        temp_k = point_data.t.values
        u_ms = point_data.u.values 
        v_ms = point_data.v.values
        
        # Geopotential Height
        if 'gh' in point_data: hgt_m = point_data.gh.values
        elif 'z' in point_data: hgt_m = point_data.z.values / 9.80665
        elif 'fi' in point_data: hgt_m = point_data.fi.values / 9.80665
        else: hgt_m = np.linspace(100, 16000, len(temp_k))

        # Moisture: Relative humidity or specific humidity (q) to dewpoint
        if 'r' in point_data:
            rh = point_data.r.values
        elif 'relhum' in point_data:
            rh = point_data.relhum.values
        else:
            rh = np.ones(len(temp_k)) * 60 # Dummy 60% if undefined
            
        # Calculate dewpoint using MetPy
        dew_k = mpcalc.dewpoint_from_relative_humidity(temp_k * units.kelvin, rh * units.percent).to('kelvin').magnitude

    except Exception as e:
        print(f"Variable mapping error: {e}")
        return _generate_dummy_sounding()

    # Sort bottom to top (highest pressure first)
    sort_idx = np.argsort(pressure_pa)[::-1]
    
    p = pressure_pa[sort_idx] / 100.0 # hPa
    z = hgt_m[sort_idx]
    t = temp_k[sort_idx] - 273.15 # C
    td = dew_k[sort_idx] - 273.15 # C
    u = u_ms[sort_idx] * 1.94384 # knots
    v = v_ms[sort_idx] * 1.94384 # knots

    # Mask missing values if any
    mask = ~np.isnan(t)
    p = p[mask]
    z = z[mask]
    t = t[mask]
    td = td[mask]
    u = u[mask]
    v = v[mask]

    # Create SHARPy profile
    prof = profile.create_profile(profile='default', pres=p, hght=z, tmpc=t, dwpc=td, u=u, v=v)
    
    # Calculate thermodynamics using SHARPy
    sfcpcl = params.parcelx(prof, flag=1) # Surface Parcel
    mupcl = params.parcelx(prof, flag=3) # Most Unstable Parcel
    
    # Calculate Kinematics
    try:
        # Bunkers storm motion returns (rstu, rstv, lstu, lstv)
        rstu, rstv, lstu, lstv = params.bunkers_storm_motion(prof)
        # Use Left Mover for southern hemisphere, Right Mover for northern
        if lat < 0:
            srh1km = winds.helicity(prof, 0, 1000, stu=lstu, stv=lstv)[0]
        else:
            srh1km = winds.helicity(prof, 0, 1000, stu=rstu, stv=rstv)[0]
        
        # Calculate 0-6km Bulk Wind Shear (often used as a proxy for effective shear in simpler UIs)
        pbot = interp.pres(prof, interp.to_msl(prof, 0))
        ptop = interp.pres(prof, interp.to_msl(prof, 6000))
        shear_u, shear_v = winds.wind_shear(prof, pbot=pbot, ptop=ptop)
        eff_shear = np.sqrt(shear_u**2 + shear_v**2) # in knots
    except Exception as e:
        print(f"Warning: Kinematics calculation failed: {e}")
        srh1km = None
        eff_shear = None

    # Format JSON
    def safe_round_prof(val):
        if np.ma.is_masked(val) or val is None or np.isnan(val):
            return None
        return round(float(val), 1)

    def safe_round(val):
        if np.ma.is_masked(val) or val is None or np.isnan(val):
            return None
        return round(float(val), 0)

    profile_json = []
    for i in range(len(p)):
        profile_json.append({
            "pressure": safe_round_prof(p[i]),
            "temperature": safe_round_prof(t[i]),
            "dewpoint": safe_round_prof(td[i]),
            "wind_speed": safe_round_prof(np.sqrt(u[i]**2 + v[i]**2)),
            "wind_direction": safe_round_prof((270 - np.rad2deg(np.arctan2(v[i], u[i]))) % 360),
            "height": safe_round_prof(z[i])
        })

    thermo_json = {
        "sbcape": safe_round(sfcpcl.bplus),
        "sbcin": safe_round(sfcpcl.bminus),
        "mucape": safe_round(mupcl.bplus),
        "mucin": safe_round(mupcl.bminus),
        "lcl": safe_round(sfcpcl.lclhght),
        "lfc": safe_round(sfcpcl.lfchght)
    }
    
    kine_json = {
        "srh_1km": safe_round(srh1km), 
        "eff_shear": safe_round(eff_shear) 
    }

    return {
        "profile": profile_json,
        "thermodynamics": thermo_json,
        "kinematics": kine_json
    }

def _generate_dummy_sounding():
    """Generates a standard UI mock sounding for frontend testing while actual AWS parsing is built"""
    p = np.linspace(1000, 100, 40)
    t = 25 - (1000 - p) * 0.08
    td = t - 5
    wspd = np.linspace(5, 80, 40)
    wdir = np.linspace(180, 270, 40)
    
    prof_arr = []
    for i in range(len(p)):
         prof_arr.append({
            "pressure": round(p[i], 1),
            "temperature": round(t[i], 1),
            "dewpoint": round(td[i], 1),
            "wind_speed": round(wspd[i], 1),
            "wind_direction": round(wdir[i], 1)
        })

    return {
        "profile": prof_arr,
        "thermodynamics": {"sbcape": 2500, "mucape": 2700, "cin": -25, "lcl": 1200, "lfc": 1800},
        "kinematics": {"srh_1km": 200, "eff_shear": 40}
    }
