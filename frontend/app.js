document.addEventListener('DOMContentLoaded', () => {
    // 1. Initialize Map
    const map = L.map('map').setView([39.8283, -98.5795], 4); // Center over US

    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>',
        subdomains: 'abcd',
        maxZoom: 20
    }).addTo(map);

    let currentMarker = null;
    let currentMapLayer = null;
    let lastLat = null;
    let lastLon = null;
    let mapTitleControl = null;

    // References to new DOM elements
    const modelSelect = document.getElementById('model-select');
    const initTimeSelect = document.getElementById('initial-time-select');
    const fhourSelect = document.getElementById('forecast-hour-select');
    const prevHourBtn = document.getElementById('prev-hour');
    const nextHourBtn = document.getElementById('next-hour');
    const titleBox = document.getElementById('selection-title-box');
    const titleText = document.getElementById('title-box-text');

    // 2. Load Metadata
    async function loadModelMetadata() {
        initTimeSelect.disabled = true;
        fhourSelect.disabled = true;
        initTimeSelect.innerHTML = '<option value="">Loading...</option>';
        fhourSelect.innerHTML = '<option value="">Loading...</option>';

        const model = modelSelect.value;
        try {
            const resp = await fetch(`/api/metadata?model=${model}`);
            if (!resp.ok) throw new Error("Metadata fetch failed");
            const meta = await resp.json();

            // Populate Initial Times
            initTimeSelect.innerHTML = '';
            meta.initial_times.forEach(run => {
                const opt = document.createElement('option');
                opt.value = run.id; // e.g. "2024030612"
                opt.textContent = run.label;
                initTimeSelect.appendChild(opt);
            });
            if (meta.initial_times.length > 0) initTimeSelect.disabled = false;

            // Populate Forecast Hours
            fhourSelect.innerHTML = '';
            meta.forecast_hours.forEach(fh => {
                const opt = document.createElement('option');
                opt.value = fh;
                opt.textContent = `Hour ${fh}`;
                fhourSelect.appendChild(opt);
            });
            if (meta.forecast_hours.length > 0) {
                fhourSelect.disabled = false;
                fhourSelect.selectedIndex = 0; // Ensure first hour is selected
            }

        } catch (e) {
            console.error(e);
            initTimeSelect.innerHTML = '<option value="">Error fetching times</option>';
            fhourSelect.innerHTML = '<option value="">Error fetching hours</option>';
        } finally {
            // Use requestAnimationFrame to ensure the browser has committed the DOM changes
            requestAnimationFrame(() => {
                updateNavButtonsStatus();
            });
            updateMapTitle();
        }
    }

    function updateMapTitle() {
        if (!mapTitleControl) {
            const MapTitle = L.Control.extend({
                onAdd: function (map) {
                    const div = L.DomUtil.create('div', 'map-title-control');
                    div.id = 'map-title-text';
                    div.style.padding = '5px 10px';
                    div.style.background = 'rgba(0, 0, 0, 0.7)';
                    div.style.color = 'white';
                    div.style.borderRadius = '4px';
                    div.style.fontWeight = 'bold';
                    div.style.pointerEvents = 'none';
                    return div;
                }
            });
            mapTitleControl = new MapTitle({ position: 'topright' }).addTo(map);
        }

        const model = modelSelect.value.toUpperCase();
        const initTimeStr = initTimeSelect.value;
        const fhour = parseInt(fhourSelect.value) || 0;

        if (!initTimeStr) {
            document.getElementById('map-title-text').textContent = "Loading Map...";
            return;
        }

        // Parse YYYYMMDDHH
        const year = parseInt(initTimeStr.substring(0, 4));
        const month = parseInt(initTimeStr.substring(4, 6)) - 1; // 0-indexed
        const day = parseInt(initTimeStr.substring(6, 8));
        const hour = parseInt(initTimeStr.substring(8, 10));

        const validTime = new Date(Date.UTC(year, month, day, hour));
        validTime.setUTCHours(validTime.getUTCHours() + fhour);

        const vYear = validTime.getUTCFullYear();
        const vMonth = (validTime.getUTCMonth() + 1).toString().padStart(2, '0');
        const vDay = validTime.getUTCDate().toString().padStart(2, '0');
        const vHour = validTime.getUTCHours().toString().padStart(2, '0');

        const title = `${model} 2 m Temp v${vYear}${vMonth}${vDay} ${vHour} UTC`;
        document.getElementById('map-title-text').textContent = title;
    }

    function updateNavButtonsStatus() {
        if (!fhourSelect || !prevHourBtn || !nextHourBtn) return;

        const currentIndex = fhourSelect.selectedIndex;
        const totalOptions = fhourSelect.options.length;

        prevHourBtn.disabled = fhourSelect.disabled || currentIndex <= 0 || totalOptions === 0;
        nextHourBtn.disabled = fhourSelect.disabled || currentIndex === -1 || currentIndex >= totalOptions - 1 || totalOptions === 0;
    }

    async function updateMapLayer() {
        const model = modelSelect.value;
        const initTime = initTimeSelect.value;
        const fhour = fhourSelect.value;

        if (!initTime || fhour === '') return;

        if (currentMapLayer) {
            map.removeLayer(currentMapLayer);
            currentMapLayer = null;
        }

        // Cache busting append so browser fetches new ones if overwritten
        const ts = new Date().getTime();
        const imgUrl = `/api/map_layer?model=${model}&init_time=${initTime}&forecast_hour=${fhour}&t=${ts}`;
        // Web Mercator limits for a perfect square projection rendering
        const maxLat = 85.05112878;
        const imageBounds = [[-maxLat, -180], [maxLat, 180]];
        currentMapLayer = L.imageOverlay(imgUrl, imageBounds, { opacity: 0.7 }).addTo(map);
    }

    // Trigger on change and on load

    async function updateSounding() {
        if (lastLat === null || lastLon === null) return;
        const model = modelSelect.value;
        const initTime = initTimeSelect.value;
        const fhour = fhourSelect.value;

        if (!initTime || fhour === '') return;
        await fetchSounding(lastLat, lastLon, model, initTime, fhour);
    }

    modelSelect.addEventListener('change', async () => {
        await loadModelMetadata();
        updateMapLayer();
        updateSounding();
        updateMapTitle();
    });
    initTimeSelect.addEventListener('change', () => {
        updateMapLayer();
        updateSounding();
        updateMapTitle();
    });
    fhourSelect.addEventListener('change', () => {
        updateNavButtonsStatus();
        updateMapLayer();
        updateSounding();
        updateMapTitle();
    });

    prevHourBtn.addEventListener('click', () => {
        if (fhourSelect.selectedIndex > 0) {
            fhourSelect.selectedIndex -= 1;
            fhourSelect.dispatchEvent(new Event('change'));
        }
    });

    nextHourBtn.addEventListener('click', () => {
        if (fhourSelect.selectedIndex < fhourSelect.options.length - 1) {
            fhourSelect.selectedIndex += 1;
            fhourSelect.dispatchEvent(new Event('change'));
        }
    });

    // Initial population
    loadModelMetadata().then(() => updateMapLayer());

    // 2. Handle Map Clicks
    map.on('click', async (e) => {
        const lat = e.latlng.lat;
        const lon = e.latlng.lng;

        lastLat = lat;
        lastLon = lon;

        // Add Marker
        if (currentMarker) {
            map.removeLayer(currentMarker);
        }
        currentMarker = L.marker([lat, lon]).addTo(map);

        const model = modelSelect.value;
        const initTime = initTimeSelect.value;
        const fhour = fhourSelect.value;

        if (!initTime || fhour === '') {
            alert("Please wait for model metadata to load or select a valid time.");
            return;
        }

        // Fetch Sounding
        await fetchSounding(lat, lon, model, initTime, fhour);
    });

    // 3. Data Fetching
    async function fetchSounding(lat, lon, model, initTime, fhour) {
        // Show Loading
        const overlay = document.getElementById('loading-overlay');
        const skewtContainer = document.getElementById('skewt-container');
        const placeholder = skewtContainer.querySelector('.placeholder-text');
        const thermoPanel = document.getElementById('thermo-panel');

        overlay.classList.remove('hidden');
        if (placeholder) placeholder.classList.add('hidden');
        titleBox.classList.add('hidden');

        try {
            // Adjust to your deployed backend URL in production if not hosted statically by FastAPI
            const apiUrl = `/api/sounding?lat=${lat}&lon=${lon}&model=${model}&init_time=${initTime}&forecast_hour=${fhour}`;
            const response = await fetch(apiUrl);

            if (!response.ok) {
                throw new Error(`API error: ${response.status}`);
            }

            const data = await response.json();

            // Plot data using skewt-js
            plotSkewT(data.profile, lat);

            if (data.status === "error_fallback_used") {
                alert("Backend error occurred. Displaying fallback mock data:\n" + data.error_message);
            }

            // Populate Thermodynamics
            updateThermoMetrics(data.thermodynamics, data.kinematics);
            thermoPanel.classList.remove('hidden');

            // Show Title Box
            titleText.textContent = `Model: ${model.toUpperCase()} | Init: ${initTime} | FHR: ${fhour} | Lat: ${lat.toFixed(4)}, Lon: ${lon.toFixed(4)}`;
            titleBox.classList.remove('hidden');

        } catch (error) {
            console.error("Error fetching sounding:", error);
            alert("Failed to retrieve sounding data. See console for details.");
        } finally {
            // Hide Loading
            overlay.classList.add('hidden');
        }
    }

    // 4. Render SkewT with dfelix/skewt-js
    function plotSkewT(profileData, lat) {
        const skewtContainer = document.getElementById('skewt-container');
        // Clear previous
        skewtContainer.innerHTML = '';

        // skewt-js expects an array of objects
        // If empty profile, skip
        if (!profileData || profileData.length === 0) {
            skewtContainer.innerHTML = '<p class="placeholder-text">No sounding profile data returned from API for this point.</p>';
            return;
        }

        // According to dfelix/skewt-js, initialization is something like:
        // var skewt = new SkewT('#skewt-container');
        // skewt.plot(profileData);
        // Note: The structure of profileData needs to match what skewt-js expects:
        // e.g. [{pres: 1000, temp: 20, dwpt: 15, wdir: 180, wspd: 10}, ...]

        try {
            const skewt = new SkewT('#skewt-container');
            const skewtData = profileData.map(level => {
                return {
                    press: parseFloat(level.pressure),
                    hght: parseFloat(level.height),
                    temp: parseFloat(level.temperature),
                    dwpt: parseFloat(level.dewpoint),
                    wdir: parseFloat(level.wind_direction),
                    wspd: parseFloat(level.wind_speed), // usually in knots
                };
            });
            skewt.plot(skewtData, { isSouthernHemisphere: lat < 0 });
        } catch (error) {
            console.error("Error plotting skewt:", error);
            skewtContainer.innerHTML = '<p class="placeholder-text text-danger">Error rendering Skew-T. Ensure D3 and skewt-js are loaded.</p>';
        }
    }

    // 5. Render SHARPy metrics
    function updateThermoMetrics(thermo, kinematics) {
        const thermoPanel = document.getElementById('thermo-data');
        thermoPanel.innerHTML = `
            <div class="thermo-grid">
                <div class="thermo-item"><strong>SBCAPE</strong><span class="thermo-value">${thermo.sbcape ?? '--'}</span><span class="thermo-unit">J/kg</span></div>
                <div class="thermo-item"><strong>SBCIN</strong><span class="thermo-value">${thermo.sbcin ?? '--'}</span><span class="thermo-unit">J/kg</span></div>
                <div class="thermo-item"><strong>MUCAPE</strong><span class="thermo-value">${thermo.mucape ?? '--'}</span><span class="thermo-unit">J/kg</span></div>
                <div class="thermo-item"><strong>MUCIN</strong><span class="thermo-value">${thermo.mucin ?? '--'}</span><span class="thermo-unit">J/kg</span></div>
            </div>
            <div class="thermo-grid">
                <div class="thermo-item"><strong>LCL</strong><span class="thermo-value">${thermo.lcl ?? '--'}</span><span class="thermo-unit">m</span></div>
                <div class="thermo-item"><strong>LFC</strong><span class="thermo-value">${thermo.lfc ?? '--'}</span><span class="thermo-unit">m</span></div>
            </div>
            <div class="thermo-grid">
                <div class="thermo-item"><strong>Eff. Shear</strong><span class="thermo-value">${kinematics.eff_shear ?? '--'}</span><span class="thermo-unit">kts</span></div>
                <div class="thermo-item"><strong>SRH 0-1 km</strong><span class="thermo-value">${kinematics.srh_1km ?? '--'}</span><span class="thermo-unit">m²/s²</span></div>
            </div>
        `;
    }
});
