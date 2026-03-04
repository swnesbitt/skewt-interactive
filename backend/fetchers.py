import asyncio
import aiohttp
import re
import os
import tempfile
from datetime import datetime, timedelta

# Temporary directory to store downloaded grib slices
TMP_DIR = tempfile.gettempdir()

class CloudFetcher:
    def __init__(self):
        self.session = None
        self._semaphore = asyncio.Semaphore(10) # Limit concurrent requests to avoid S3 530/throttling

    async def get_session(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    async def fetch_byte_range(self, url, start, end):
        async with self._semaphore:
            session = await self.get_session()
            headers = {"Range": f"bytes={start}-{end}"}
            async with session.get(url, headers=headers) as response:
                if response.status in (200, 206):
                    return await response.read()
                else:
                    raise Exception(f"Failed to fetch {url} range {start}-{end}. Status: {response.status}")

    async def _fetch_byte_ranges(self, url, ranges, filename):
        """Fetches multiple byte ranges concurrently and merges them into a single file."""
        tasks = []
        for start, length in ranges:
            # Note: length in ECMWF index is actual length, so end is start + length - 1
            tasks.append(self.fetch_byte_range(url, start, start + length - 1))
            
        chunks = await asyncio.gather(*tasks)
        downloaded_bytes = bytearray()
        for chunk in chunks:
            downloaded_bytes.extend(chunk)

        tmp_path = os.path.join(TMP_DIR, filename)
        with open(tmp_path, "wb") as f:
            f.write(downloaded_bytes)
        return tmp_path


class GFSFetcher(CloudFetcher):
    """Fetches NOAA GFS from AWS Open Data (noaa-gfs-bdp-pds)"""
    
    def __init__(self):
        super().__init__()
        self.base_url = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"

    async def get_available_runs(self):
        """
        Dynamically calculates the last 4 valid initial run times relative to the current UTC time.
        GFS runs are at 00z, 06z, 12z, 18z. Data is usually available ~4-5 hours after the run.
        To be safe, we look back up to 27 hours from the current time.
        """
        from datetime import timedelta
        now = datetime.utcnow()
        runs = []
        
        # Start looking from a few hours ago to account for AWS processing delay
        check_time = now - timedelta(hours=4)
        
        # Walk backward to find the last 4 valid runs (00, 06, 12, 18)
        # 27 hours gives us plenty of window to find 4 runs.
        for h_back in range(27):
            t = check_time - timedelta(hours=h_back)
            if t.hour in [0, 6, 12, 18]:
                date_str = t.strftime("%Y%m%d")
                hour_str = f"{t.hour:02d}"
                run_id = f"{date_str}{hour_str}"
                
                # Check for uniqueness
                if not any(r['id'] == run_id for r in runs):
                    runs.append({
                        "id": run_id,
                        "date": date_str,
                        "hour": hour_str,
                        "label": f"{date_str} {hour_str}Z"
                    })
                
                if len(runs) >= 4:
                    break
                    
        return runs

    def get_forecast_hours(self):
        """Returns the list of valid forecast hours for this model."""
        # GFS is every 1 hour out to 120, then every 3. 
        # For simplicity, let's provide 0 to 84 by 1s, then 90 to 120 by 3s.
        fh = list(range(0, 85)) + list(range(87, 121, 3))
        return fh

    async def fetch_sounding_grib(self, date_str: str, hour_str: str, forecast_hour: int = 0):
        """
        Downloads only the isobaric variables needed for a sounding from the GFS .idx file.
        Needed: HGT, TMP, RH/DPT, UGRD, VGRD at mb levels.
        """
        fhr_str = f"{forecast_hour:03d}"
        prefix = f"gfs.{date_str}/{hour_str}/atmos/gfs.t{hour_str}z.pgrb2.0p25.f{fhr_str}"
        idx_url = f"{self.base_url}/{prefix}.idx"
        grib_url = f"{self.base_url}/{prefix}"

        session = await self.get_session()
        async with session.get(idx_url) as resp:
            if resp.status != 200:
                raise Exception(f"Failed to find GFS index file at {idx_url}")
            idx_text = await resp.text()

        lines = idx_text.strip().split('\n')
        
        # Parse the index file
        # Format: 1:0:d=2024030600:PRMSL:mean sea level:1 hour fcst:
        byte_ranges = []
        matches = []
        
        # We need isobaric levels
        # Variables: TMP, HGT, UGRD, VGRD, RH
        wanted_vars = {"TMP", "HGT", "UGRD", "VGRD", "RH", "DPT"}

        for i, line in enumerate(lines):
            parts = line.split(':')
            if len(parts) < 5: continue
            
            offset = int(parts[1])
            var_name = parts[3]
            level = parts[4]

            if var_name in wanted_vars and "mb" in level:
                # Find the next offset to determine range
                end_byte = ""
                if i + 1 < len(lines):
                    next_parts = lines[i+1].split(':')
                    if len(next_parts) > 1:
                        end_byte = int(next_parts[1]) - 1
                
                matches.append((offset, end_byte))

        if not matches:
            raise Exception("No matching variables found in GFS index.")

        filename = f"gfs_sounding_{date_str}_{hour_str}_{fhr_str}.grib2"
        # Convert GFS (start, end) to (start, length) for _fetch_byte_ranges
        ranges = []
        for start, end in matches:
            if end == "":
                # We don't know the end, so we can't easily use _fetch_byte_ranges 
                # unless we assume a large chunk or fetch separately.
                # For GFS, the last record usually has no next offset.
                # Let's just fetch it as a single chunk if needed.
                pass 
            else:
                ranges.append((start, end - start + 1))
        
        return await self._fetch_byte_ranges(grib_url, ranges, filename)

    async def fetch_map_layer_grib(self, date_str: str, hour_str: str, forecast_hour: int = 0):
        """
        Downloads only the TMP:2 m above ground variable for map overlay.
        """
        fhr_str = f"{forecast_hour:03d}"
        prefix = f"gfs.{date_str}/{hour_str}/atmos/gfs.t{hour_str}z.pgrb2.0p25.f{fhr_str}"
        idx_url = f"{self.base_url}/{prefix}.idx"
        grib_url = f"{self.base_url}/{prefix}"

        session = await self.get_session()
        async with session.get(idx_url) as resp:
            if resp.status != 200:
                raise Exception(f"Failed to find GFS index file at {idx_url}")
            idx_text = await resp.text()

        lines = idx_text.strip().split('\n')
        target_span = None

        for i, line in enumerate(lines):
            parts = line.split(':')
            if len(parts) < 5: continue
            var_name = parts[3]
            level = parts[4]

            if var_name == "TMP" and "2 m above ground" in level:
                start_byte = int(parts[1])
                end_byte = ""
                if i + 1 < len(lines):
                    next_parts = lines[i+1].split(':')
                    if len(next_parts) > 1:
                        end_byte = int(next_parts[1]) - 1
                target_span = (start_byte, end_byte)
                break

        if not target_span:
            raise Exception("TMP 2m not found in GFS index.")

        chunk = await self.fetch_byte_range(grib_url, target_span[0], target_span[1])
        tmp_path = os.path.join(TMP_DIR, f"gfs_tmp2m_{date_str}_{hour_str}_{fhr_str}.grib2")
        with open(tmp_path, "wb") as f:
            f.write(chunk)
        return tmp_path

class ECMWFFetcher(CloudFetcher):
    """Fetches ECMWF HRES from AWS Open Data (ecmwf-forecasts)"""
    # ECMWF Open data structure is a bit different. They provide 0.4 degree GRIBs.
    # URLs: https://ecmwf-forecasts.s3.amazonaws.com/20240306/00z/0p4-beta/oper/20240306000000-0h-oper-fc.grib2
    
    def __init__(self):
        super().__init__()
        self.base_url = "https://ecmwf-forecasts.s3.amazonaws.com"

    async def get_available_runs(self):
        # ECMWF runs twice daily, at 00z and 12z. Available ~8 hours later.
        runs = []
        now = datetime.utcnow()
        
        # Check last 3 days
        for i in range(3):
            d = now - timedelta(days=i)
            date_str = d.strftime("%Y%m%d")
            for h in [12, 0]:
                hour_str = f"{h:02d}"
                # In a real app, we might verify via S3, but for now we'll stick to heuristic
                # to avoid excessive S3 listing calls.
                runs.append({
                    "id": f"{date_str}{hour_str}",
                    "date": date_str,
                    "hour": hour_str,
                    "label": f"{date_str} {hour_str}Z"
                })
        return runs[:4]

    def get_forecast_hours(self):
        # ECMWF Oper provides out to 144h every 3h, then every 6h.
        return list(range(0, 145, 3))

    async def fetch_sounding_grib(self, date_str: str, hour_str: str, forecast_hour: int = 0):
        # ECMWF HRES IFS 0.25deg
        fhr_str = f"{forecast_hour}h"
        base_name = f"{date_str}{hour_str}0000-{fhr_str}-oper-fc"
        prefix_base = f"{date_str}/{hour_str}z/ifs/0p25/oper/{base_name}"
        idx_url = f"{self.base_url}/{prefix_base}.index"
        grib_url = f"{self.base_url}/{prefix_base}.grib2"
        file_name = f"{base_name}.grib2"
        
        session = await self.get_session()
        async with session.get(idx_url) as resp:
            if resp.status != 200:
                print(f"ECMWF Index 404: {idx_url}. Falling back to full download (Caution: Large).")
                return await self._download_full(grib_url, file_name)
            idx_text = await resp.text()

        # ECMWF Index is JSON per line
        # Params: t, r, u, v, gh (levtype=pl)
        # Surface: 2t, 2d, 10u, 10v, sp (levtype=sfc)
        import json
        ranges = []
        for line in idx_text.strip().split('\n'):
            item = json.loads(line)
            # We want pressure levels (pl) for main sounding
            if item.get('levtype') == 'pl':
                if item.get('param') in ['t', 'r', 'u', 'v', 'gh']:
                    ranges.append((int(item['_offset']), int(item['_length'])))
            # Also get surface 2t, 2d if available for the bottom of the sounding
            elif item.get('levtype') == 'sfc':
                if item.get('param') in ['2t', '2d', '10u', '10v', 'sp']:
                    ranges.append((int(item['_offset']), int(item['_length'])))

        if not ranges:
            return await self._download_full(grib_url, file_name)

        return await self._fetch_byte_ranges(grib_url, ranges, f"ecmwf_{date_str}_{hour_str}_{forecast_hour}.grib2")

    async def fetch_map_layer_grib(self, date_str: str, hour_str: str, forecast_hour: int = 0):
        fhr_str = f"{forecast_hour}h"
        base_name = f"{date_str}{hour_str}0000-{fhr_str}-oper-fc"
        prefix_base = f"{date_str}/{hour_str}z/ifs/0p25/oper/{base_name}"
        idx_url = f"{self.base_url}/{prefix_base}.index"
        grib_url = f"{self.base_url}/{prefix_base}.grib2"
        file_name = f"{base_name}.grib2"
        
        session = await self.get_session()
        async with session.get(idx_url) as resp:
            if resp.status != 200:
                return await self._download_full(grib_url, file_name)
            idx_text = await resp.text()

        import json
        ranges = []
        for line in idx_text.strip().split('\n'):
            item = json.loads(line)
            if item.get('levtype') == 'sfc' and item.get('param') == '2t':
                ranges.append((int(item['_offset']), int(item['_length'])))
                break

        if not ranges:
            return await self._download_full(grib_url, file_name)
            
        return await self._fetch_byte_ranges(grib_url, ranges, f"ecmwf_map_{date_str}_{hour_str}_{forecast_hour}.grib2")
        
    async def _download_full(self, url, filename):
        tmp_path = os.path.join(TMP_DIR, f"ecmwf_sounding_{filename}")
        if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0: return tmp_path
        
        session = await self.get_session()
        async with session.get(url) as resp:
            if resp.status == 200:
                with open(tmp_path, "wb") as f:
                    f.write(await resp.read())
                return tmp_path
            raise Exception(f"Failed to fetch ECMWF grib: {url}")

class ICONFetcher(CloudFetcher):
    """Fetches ICON from AWS Open Data (dwd-icon-global-pds)"""
    def __init__(self):
        super().__init__()
        self.base_url = "https://dwd-icon-global-pds.s3.eu-central-1.amazonaws.com"

    async def get_available_runs(self):
        # ICON runs 00, 06, 12, 18
        from datetime import timedelta
        now = datetime.utcnow()
        runs = []
        check_time = now - timedelta(hours=4)
        for h_back in range(27):
            t = check_time - timedelta(hours=h_back)
            if t.hour in [0, 6, 12, 18]:
                date_str = t.strftime("%Y%m%d")
                hour_str = f"{t.hour:02d}"
                run_id = f"{date_str}{hour_str}"
                if not any(r['id'] == run_id for r in runs):
                    runs.append({"id": run_id, "date": date_str, "hour": hour_str, "label": f"{date_str} {hour_str}Z"})
                if len(runs) >= 4:
                    break
        return runs

    def get_forecast_hours(self):
        # ICON provides out to 120h every 3h typically
        return list(range(0, 123, 3))

    async def fetch_sounding_grib(self, date_str: str, hour_str: str, forecast_hour: int = 0):
        # ICON data is typically split by variable and level on DWD OpenData.
        # We need a profile of levels for the Skew-T. We selectively download standard pressure levels.
        # DWD provides: 1000, 950, 925, 900, 850, 800, 700, 600, 500, 400, 300, 250, 200, 150, 100
        import bz2
        
        variables = ['t', 'relhum', 'u', 'v', 'fi']
        levels = ['1000', '925', '850', '700', '500', '250', '100']
        fhr_str = f"{forecast_hour:03d}"
        session = await self.get_session()
        
        async def download_level(var, level):
            base_url = f"https://opendata.dwd.de/weather/nwp/icon/grib/{hour_str}/{var.lower()}"
            filename = f"icon_global_icosahedral_pressure-level_{date_str}{hour_str}_{fhr_str}_{level}_{var.upper()}.grib2.bz2"
            url = f"{base_url}/{filename}"
            
            tmp_path_bz2 = os.path.join(TMP_DIR, filename)
            tmp_path_grib = tmp_path_bz2.replace('.bz2', '')
            if os.path.exists(tmp_path_grib): return tmp_path_grib
            
            async with session.get(url) as resp:
                if resp.status == 200:
                    with open(tmp_path_bz2, 'wb') as f:
                        f.write(await resp.read())
                    with open(tmp_path_bz2, 'rb') as f_in, open(tmp_path_grib, 'wb') as f_out:
                        f_out.write(bz2.decompress(f_in.read()))
                    os.remove(tmp_path_bz2)
                    return tmp_path_grib
                return None

        import asyncio
        tasks = []
        for var in variables:
            for lvl in levels:
                tasks.append(download_level(var, lvl))
                
        results = await asyncio.gather(*tasks)
        paths = [p for p in results if p is not None]
        
        if not paths:
            raise Exception("Failed to fetch ICON sub-files.")
            
        return paths

    async def fetch_map_layer_grib(self, date_str: str, hour_str: str, forecast_hour: int = 0):
        # Fetch the single-level t_2m variable from DWD OpenData.
        import bz2
        fhr_str = f"{forecast_hour:03d}"
        
        base_url = f"https://opendata.dwd.de/weather/nwp/icon/grib/{hour_str}/t_2m"
        filename = f"icon_global_icosahedral_single-level_{date_str}{hour_str}_{fhr_str}_T_2M.grib2.bz2"
        grib_url = f"{base_url}/{filename}"
        
        tmp_path_bz2 = os.path.join(TMP_DIR, filename)
        tmp_path_grib = tmp_path_bz2.replace('.bz2', '')
        
        if os.path.exists(tmp_path_grib): return tmp_path_grib
        
        session = await self.get_session()
        async with session.get(grib_url) as resp:
            if resp.status == 200:
                with open(tmp_path_bz2, "wb") as f:
                    f.write(await resp.read())
                with open(tmp_path_bz2, 'rb') as f_in, open(tmp_path_grib, 'wb') as f_out:
                    f_out.write(bz2.decompress(f_in.read()))
                os.remove(tmp_path_bz2)
                return tmp_path_grib
            raise Exception(f"Failed to fetch ICON t_2m: {grib_url} - status {resp.status}")

# Singletons
gfs_fetcher = GFSFetcher()
ecmwf_fetcher = ECMWFFetcher()
icon_fetcher = ICONFetcher()
