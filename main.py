import obspython as obs
import queue
import threading
import base64
import json
import websocket
import os
from pathlib import Path
from dotenv import load_dotenv

OVERLAY_SCENE = "VTubing"
IMAGE_GROUP_SOURCE = "Gacha Images"
TEXT_GROUP_SOURCE = "Gacha Text"
TEXT_SOURCES = ["G Text 1", "G Text 2", "G Text 3", "G Text 4", "G Text 5", "User Text"]
IMAGE_SOURCES = ["G Image 1", "G Image 2", "G Image 3", "G Image 4", "G Image 5"]

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)
WS_URL = os.getenv("OBS_WS_URL", "ws://127.0.0.1:8765")
WS_SECRET = os.getenv("WS_SECRET")

# Thread communication
events = queue.Queue()
gacha_pulls = queue.Queue()
stop_event = threading.Event()
obs_socket = None

gacha_cooldown = 5000 # milliseconds
gacha_on_cooldown = False

def script_description():
    return "This is a gacha thingy!"

def set_popup_visible(visible):
    events.put(("log", f"Overlay Scene: {OVERLAY_SCENE}"))
    scene_source = obs.obs_get_source_by_name(OVERLAY_SCENE)
    scene = obs.obs_scene_from_source(scene_source)
    item = obs.obs_scene_find_source(scene, IMAGE_GROUP_SOURCE)
    text = obs.obs_scene_find_source(scene, TEXT_GROUP_SOURCE)

    obs.obs_sceneitem_set_visible(item, visible)
    obs.obs_sceneitem_set_visible(text, visible)

def change_text(source: int, text: str):
    update_source(TEXT_SOURCES[source], "text", text)

def change_image(source: int, file_path):
    update_source(IMAGE_SOURCES[source], "file", file_path)

def update_source(source_name, key, value):
    source = obs.obs_get_source_by_name(source_name)

    if source is None:
        obs.script_log(
            obs.LOG_WARNING, f"Source not found: {source_name}"
        )
        return

    try:
        settings = obs.obs_source_get_settings(source)

        try:
            obs.obs_data_set_string(settings, key, value)
            obs.obs_source_update(source, settings)
        finally:
            obs.obs_data_release(settings)
    finally:
        obs.obs_source_release(source)

def hide_gacha():
    obs.timer_remove(hide_gacha)
    set_popup_visible(False)

#BAD BAD CODE, FIX LATER
def show_gacha(username, data):
    
    set_popup_visible(True)
    
    change_text(5, f"{username} rolled the Gacha!")
    for i in range(5):
        item = data["items"][i]
        change_text(i, f"{item}")
        
        local_path = (
            Path(__file__).resolve().parent
            / "Gacha Drops"
            / Path(data["item_filenames"][i]).name
        )
        
        change_image(i, str(local_path))
    obs.timer_remove(hide_gacha)
    obs.timer_add(hide_gacha, 5000)
    
def script_properties():
    ui = obs.obs_properties_create()

    obs.obs_properties_add_text(
        ui, "Overlay_Scene", "Overlay Scene", obs.OBS_TEXT_DEFAULT
    )

    obs.obs_properties_add_text(
        ui, "Image_Group_Source", "Image Group Source", obs.OBS_TEXT_DEFAULT
    )

    obs.obs_properties_add_text(
        ui, "Text_Group_Source", "Text Group Source", obs.OBS_TEXT_DEFAULT
    )

    obs.obs_properties_add_editable_list(
        ui, "Text_Sources", "Text Sources",
        obs.OBS_EDITABLE_LIST_TYPE_STRINGS, "", ""
    )

    obs.obs_properties_add_editable_list(
        ui, "Image_Sources", "Image Sources",
        obs.OBS_EDITABLE_LIST_TYPE_STRINGS, "", ""
    )

    return ui

def script_update(settings):
    global OVERLAY_SCENE, IMAGE_GROUP_SOURCE, TEXT_GROUP_SOURCE
    global TEXT_SOURCES, IMAGE_SOURCES

    OVERLAY_SCENE = obs.obs_data_get_string(settings, "Overlay_Scene")
    IMAGE_GROUP_SOURCE = obs.obs_data_get_string(settings, "Image_Group_Source")
    TEXT_GROUP_SOURCE = obs.obs_data_get_string(settings, "Text_Group_Source")

    # Read Text Sources
    TEXT_SOURCES = []
    text_array = obs.obs_data_get_array(settings, "Text_Sources")

    if text_array is not None:
        for i in range(obs.obs_data_array_count(text_array)):
            item = obs.obs_data_array_item(text_array, i)
            TEXT_SOURCES.append(obs.obs_data_get_string(item, "value"))
            obs.obs_data_release(item)

        obs.obs_data_array_release(text_array)

    # Read Image Sources
    IMAGE_SOURCES = []
    image_array = obs.obs_data_get_array(settings, "Image_Sources")

    if image_array is not None:
        for i in range(obs.obs_data_array_count(image_array)):
            item = obs.obs_data_array_item(image_array, i)
            IMAGE_SOURCES.append(obs.obs_data_get_string(item, "value"))
            obs.obs_data_release(item)

        obs.obs_data_array_release(image_array)

def download_gacha_image(data):
    file_path = Path(__file__).resolve().parent / "Gacha Drops"
    file_path.mkdir(parents=True, exist_ok=True)
    
    filename = data['image_filename']
    
    if Path(filename).suffix.lower() not in {
        ".png", ".jpg", ".jpeg", ".webp", ".gif"
    }:
        raise ValueError("Unsupported image format")

    image_path = file_path / filename

    if image_path.is_file():
        return str(image_path)
    
    image_bytes = base64.b64decode(
        data["image_data"],
        validate=True
    )
    
    temp_path = image_path.with_name(filename + ".part")
    temp_path.write_bytes(image_bytes)
    temp_path.replace(image_path)

    return str(image_path)

def script_load(settings):
    set_popup_visible(False)
    obs.script_log(obs.LOG_INFO, "Script loaded mmmm")
    obs.script_log(obs.LOG_INFO, WS_URL)
    
    obs.timer_add(process_events, 100)

    if not WS_SECRET:
        obs.script_log(
            obs.LOG_ERROR,
            "WS_SECRET is missing!"
        )
        return

    stop_event.clear()

    threading.Thread(
        target=listen_to_server,
        daemon=True
    ).start()

def script_unload():
    stop_event.set()

    if obs_socket is not None:
        obs_socket.close()

    obs.timer_remove(process_events)
    obs.timer_remove(hide_gacha)

current_gacha = None

def gacha_cooldown_end():
    global gacha_on_cooldown
    gacha_on_cooldown = False
    obs.timer_remove(gacha_cooldown_end)

def process_events():
    global current_gacha
    global gacha_on_cooldown

    while not events.empty():
        event_type, data = events.get()

        if event_type == "gacha":
            current_gacha = data 
            gacha_pulls.put(data)

        elif event_type == "log":
            obs.script_log(obs.LOG_INFO, data)

        elif event_type == "error":
            obs.script_log(obs.LOG_ERROR, data)
            
    if not gacha_on_cooldown and not gacha_pulls.empty():
        data = gacha_pulls.get()
        show_gacha(data["username"], data)
        gacha_on_cooldown = True
        obs.timer_add(gacha_cooldown_end, gacha_cooldown)

def listen_to_server():
    global obs_socket

    def on_open(ws):
        # Authenticate with your remote server
        ws.send(json.dumps({
            "token": WS_SECRET
        }))
        
        # Download all images on startup
        ws.send(json.dumps({
            "type": "sync_images"
        }))

        events.put(("log", "Connected to WebSocket!"))

    def on_message(ws, message):
        try:
            data = json.loads(message)
            
            if data.get("type") == "gacha_image":
                download_gacha_image(data)

            elif data.get("type") == "sync_complete":
                print("yippeee download worked")

            elif data.get("type") == "gacha":
                events.put(("gacha", data))

        except Exception as error:
            events.put(("error", str(error)))

    def on_error(ws, error):
        events.put(("error", str(error)))

    def on_close(ws, close_code, close_message):
        events.put(("log", "WebSocket disconnected!"))

    while not stop_event.is_set():
        try:
            obs_socket = websocket.WebSocketApp(
                WS_URL,
                on_open=on_open,
                on_message=on_message,
                on_error=on_error,
                on_close=on_close
            )

            obs_socket.run_forever()

        except Exception as error:
            events.put(("error", str(error)))

        # Wait 5 seconds before reconnecting
        if stop_event.wait(10):
            break
