GATEWAY_TOOLS = {
    "move_head": {
        "type": "object",
        "properties": {
            "yaw": {"type": "integer", "minimum": -90, "maximum": 90},
            "pitch": {"type": "integer", "minimum": 5, "maximum": 85},
            "speed": {"type": "integer", "minimum": 10, "maximum": 200, "default": 100},
        },
        "required": ["yaw", "pitch"],
        "additionalProperties": False,
    },
    "set_avatar": {
        "type": "object",
        "properties": {
            "face": {"type": "string"},
        },
        "required": ["face"],
        "additionalProperties": False,
    },
    "set_mouth": {
        "type": "object",
        "properties": {
            "mouth": {"type": "string"},
        },
        "required": ["mouth"],
        "additionalProperties": False,
    },
    "set_blink": {
        "type": "object",
        "properties": {
            "enabled": {"type": "boolean"},
        },
        "required": ["enabled"],
        "additionalProperties": False,
    },
    "set_all_leds": {
        "type": "object",
        "properties": {
            "r": {"type": "integer", "minimum": 0, "maximum": 255},
            "g": {"type": "integer", "minimum": 0, "maximum": 255},
            "b": {"type": "integer", "minimum": 0, "maximum": 255},
        },
        "required": ["r", "g", "b"],
        "additionalProperties": False,
    },
    "set_led": {
        "type": "object",
        "properties": {
            "index": {"type": "integer", "minimum": 0},
            "r": {"type": "integer", "minimum": 0, "maximum": 255},
            "g": {"type": "integer", "minimum": 0, "maximum": 255},
            "b": {"type": "integer", "minimum": 0, "maximum": 255},
        },
        "required": ["index", "r", "g", "b"],
        "additionalProperties": False,
    },
    "set_leds": {
        "type": "object",
        "properties": {
            "colors": {"type": "array"},
        },
        "required": ["colors"],
        "additionalProperties": False,
    },
    "clear_leds": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "take_photo": {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
        },
        "required": ["question"],
        "additionalProperties": False,
    },
    "get_status": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "get_device_info": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "cancel_reflex": {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    },
    "list_running_reflexes": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "move_head_angles": {
        "type": "object",
        "properties": {
            "angles": {
                "type": "object",
                "properties": {
                    "yaw": {"type": "number", "minimum": -3.14, "maximum": 3.14},
                    "pitch": {"type": "number", "minimum": -1.57, "maximum": 1.57},
                    "roll": {"type": "number", "minimum": -3.14, "maximum": 3.14},
                },
                "required": ["yaw", "pitch"],
            },
        },
        "required": ["angles"],
        "additionalProperties": False,
    },
    "set_face": {
        "type": "object",
        "properties": {
            "avatar": {"type": "string", "enum": ["thinking", "happy", "sad", "neutral", "surprised", "angry"]},
            "intensity": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 1.0},
        },
        "required": ["avatar"],
        "additionalProperties": False,
    },
    "set_led_pattern": {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "enum": ["pulse", "solid", "breathe", "rainbow"]},
            "color": {"type": "string"},
            "duration": {"type": "number", "minimum": 0, "default": 0},
        },
        "required": ["pattern", "color"],
        "additionalProperties": False,
    },
    "speak": {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "voice": {"type": "string", "default": "default"},
        },
        "required": ["text"],
        "additionalProperties": False,
    },
    "get_robot_state": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
}