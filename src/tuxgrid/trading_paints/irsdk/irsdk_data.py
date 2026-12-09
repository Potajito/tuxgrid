"""
iRacing SDK constants & enums

Format reference: kutu/pyirsdk 1.3.7 (MIT), irsdk_defines.h.
Only constants & enums relevant to read-only telemetry access are included;
broadcast/replay control enums are intentionally omitted.
"""

from __future__ import annotations

# Named-section constants (irsdk_defines.h)
MEMMAP_FILE_NAME = "Local\\IRSDKMemMapFileName"
DATA_VALID_EVENT_NAME = "Local\\IRSDKDataValidEvent"
BROADCAST_MSG_NAME = "IRSDK_BROADCASTMSG"

# iRacing creates the named section with this fixed size (pyirsdk MEMMAPFILESIZE)
MEMMAP_FILE_SIZE = 1164 * 1024

# Default '/dev/shm' mirror file name, set with the bridge, e.g.
# wine2linux --from-wine 'Local\IRSDKMemMapFileName|irsdk_mirror' --dest-root /dev/shm
DEFAULT_MIRROR_NAME = "irsdk_mirror"

# Header status bitfield
STATUS_CONNECTED = 1

# irsdk_varType index -> struct format char / name
VAR_TYPE_MAP = ["c", "?", "i", "I", "f", "d"]
VAR_TYPE_NAMES = ["char", "bool", "int", "bitmask", "float", "double"]


class EngineWarnings:
    water_temp_warning    = 0x0001
    fuel_pressure_warning = 0x0002
    oil_pressure_warning  = 0x0004
    engine_stalled        = 0x0008
    pit_speed_limiter     = 0x0010
    rev_limiter_active    = 0x0020
    oil_temp_warning      = 0x0040
    mand_rep_needed       = 0x0080 # car needs mandatory repairs
    opt_rep_needed        = 0x0100 # car needs optional repairs


class Flags:
    # global flags
    checkered        = 0x0001
    white            = 0x0002
    green            = 0x0004
    yellow           = 0x0008
    red              = 0x0010
    blue             = 0x0020
    debris           = 0x0040
    crossed          = 0x0080
    yellow_waving    = 0x0100
    one_lap_to_green = 0x0200
    green_held       = 0x0400
    ten_to_go        = 0x0800
    five_to_go       = 0x1000
    random_waving    = 0x2000
    caution          = 0x4000
    caution_waving   = 0x8000

    # drivers black flags
    black              = 0x010000
    disqualify         = 0x020000
    servicible         = 0x040000 # car is allowed service (not a flag)
    furled             = 0x080000
    repair             = 0x100000 # Meatball - car has a dangerous mechanical problem that needs repairing
    dq_scoring_invalid = 0x200000 # Has this car been disqualified and their score card ripped up? ALSO SET .disqualify!

    # start lights
    start_hidden = 0x10000000
    start_ready  = 0x20000000
    start_set    = 0x40000000
    start_go     = 0x80000000


class TrkLoc:
    not_in_world    = -1
    off_track       = 0
    in_pit_stall    = 1
    aproaching_pits = 2
    on_track        = 3


class TrkSurf:
    not_in_world  = -1
    undefined     =  0
    asphalt_1     =  1
    asphalt_2     =  2
    asphalt_3     =  3
    asphalt_4     =  4
    concrete_1    =  5
    concrete_2    =  6
    racing_dirt_1 =  7
    racing_dirt_2 =  8
    paint_1       =  9
    paint_2       = 10
    rumble_1      = 11
    rumble_2      = 12
    rumble_3      = 13
    rumble_4      = 14
    grass_1       = 15
    grass_2       = 16
    grass_3       = 17
    grass_4       = 18
    dirt_1        = 19
    dirt_2        = 20
    dirt_3        = 21
    dirt_4        = 22
    sand          = 23
    gravel_1      = 24
    gravel_2      = 25
    grasscrete    = 26
    astroturf     = 27


class SessionState:
    invalid     = 0
    get_in_car  = 1
    warmup      = 2
    parade_laps = 3
    racing      = 4
    checkered   = 5
    cool_down   = 6


class CameraState:
    is_session_screen       = 0x0001 # the camera tool can only be activated if viewing the session screen (out of car)
    is_scenic_active        = 0x0002 # the scenic camera is active (no focus car)

    # these can be changed with a broadcast message
    cam_tool_active         = 0x0004
    ui_hidden               = 0x0008
    use_auto_shot_selection = 0x0010
    use_temporary_edits     = 0x0020
    use_key_acceleration    = 0x0040
    use_key10x_acceleration = 0x0080
    use_mouse_aim_mode      = 0x0100


class TrackWetness:
    unknown          = 0
    dry              = 1
    mostly_dry       = 2
    very_lightly_wet = 3
    lightly_wet      = 4
    moderately_wet   = 5
    very_wet         = 6
    extremely_wet    = 7


class PaceMode:
    single_file_start   = 0
    double_file_start   = 1
    single_file_restart = 2
    double_file_restart = 3
    not_pacing          = 4


class PaceFlags:
    end_of_line  = 0x0001
    free_pass    = 0x0002
    waved_around = 0x0004


class CarLeftRight:
    off            = 0
    clear          = 1 # no cars around us.
    car_left       = 2 # there is a car to our left.
    car_right      = 3 # there is a car to our right.
    car_left_right = 4 # there are cars on each side.
    two_cars_left  = 5 # there are two cars to our left.
    two_cars_right = 6 # there are two cars to our right.


class PitSvFlags:
    lf_tire_change     = 0x01
    rf_tire_change     = 0x02
    lr_tire_change     = 0x04
    rr_tire_change     = 0x08
    fuel_fill          = 0x10
    windshield_tearoff = 0x20
    fast_repair        = 0x40


class PitSvStatus:
    # status
    none            = 0
    in_progress     = 1
    complete        = 2
    # errors
    too_far_left    = 100
    too_far_right   = 101
    too_far_forward = 102
    too_far_back    = 103
    bad_angle       = 104
    cant_fix_that   = 105


class IncidentFlags:
    # first byte is incident report flag
    # only one of these will be used
    rep_no_report                    = 0x0000 # no penalty
    rep_out_of_control               = 0x0001 # "Loss of Control (2x)"
    rep_off_track                    = 0x0002 # "Off Track (1x)"
    rep_off_track_ongoing            = 0x0003 # not currently sent
    rep_contact_with_world           = 0x0004 # "Contact (0x)"
    rep_collision_with_world         = 0x0005 # "Contact (2x)"
    rep_collision_with_world_ongoing = 0x0006 # not currently sent
    rep_contact_with_car             = 0x0007 # "Car Contact (0x)"
    rep_collision_with_car           = 0x0008 # "Car Contact (4x)"

    # second byte is incident penalty
    # only one of these will be used
    pen_no_report                    = 0x0000 # no penalty
    pen_zero_x                       = 0x0100 # 0x
    pen_one_x                        = 0x0200 # 1x
    pen_two_x                        = 0x0300 # 2x
    pen_four_x                       = 0x0400 # 4x

    # not enums, used to seperate the above incident report field from the incident penalty field
    rep_mask                         = 0x00FF
    pen_mask                         = 0xFF00
