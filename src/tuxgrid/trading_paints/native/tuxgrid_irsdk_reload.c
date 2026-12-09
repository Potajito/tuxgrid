#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

#define IRSDK_BROADCAST_MSG_NAME "IRSDK_BROADCASTMSG"
#define IRSDK_BROADCAST_RELOAD_TEXTURES 7U
#define IRSDK_RELOAD_TEXTURES_ALL 0U
#define IRSDK_RELOAD_TEXTURES_CAR_IDX 1U

static int ascii_eq(const char *a, const char *b) {
    while (*a && *b) {
        if (*a != *b) {
            return 0;
        }
        ++a;
        ++b;
    }
    return *a == '\0' && *b == '\0';
}

static const char *skip_ws(const char *p) {
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') {
        ++p;
    }
    return p;
}

static const char *next_token(const char *p, char *buf, int buf_cap) {
    int i = 0;
    p = skip_ws(p);
    if (*p == '\0') {
        buf[0] = '\0';
        return p;
    }
    if (*p == '"') {
        ++p;
        while (*p && *p != '"') {
            if (i < buf_cap - 1) {
                buf[i++] = *p;
            }
            ++p;
        }
        if (*p == '"') {
            ++p;
        }
    } else {
        while (*p && *p != ' ' && *p != '\t' && *p != '\r' && *p != '\n') {
            if (i < buf_cap - 1) {
                buf[i++] = *p;
            }
            ++p;
        }
    }
    buf[i] = '\0';
    return p;
}

static int parse_nonneg_int(const char *s, int *out) {
    long val = 0;
    if (!s || *s == '\0') {
        return 0;
    }
    while (*s) {
        if (*s < '0' || *s > '9') {
            return 0;
        }
        val = val * 10 + (*s - '0');
        if (val > 0x7FFFFFFFL) {
            return 0;
        }
        ++s;
    }
    *out = (int)val;
    return 1;
}

void WINAPI tuxgrid_reload_entry(void) {
    const char *cmd = GetCommandLineA();
    char tok[128];
    UINT mode = IRSDK_RELOAD_TEXTURES_ALL;
    int car_idx = 0;

    /* Skip executable name (argv[0]). */
    cmd = next_token(cmd, tok, (int)sizeof(tok));

    for (;;) {
        cmd = next_token(cmd, tok, (int)sizeof(tok));
        if (tok[0] == '\0') {
            break;
        }
        if (ascii_eq(tok, "--all")) {
            mode = IRSDK_RELOAD_TEXTURES_ALL;
            car_idx = 0;
        } else if (ascii_eq(tok, "--car-idx")) {
            cmd = next_token(cmd, tok, (int)sizeof(tok));
            if (!parse_nonneg_int(tok, &car_idx)) {
                ExitProcess(1);
            }
            mode = IRSDK_RELOAD_TEXTURES_CAR_IDX;
        } else {
            ExitProcess(1);
        }
    }

    UINT msg = RegisterWindowMessageA(IRSDK_BROADCAST_MSG_NAME);
    if (msg == 0U) {
        ExitProcess(2);
    }

    WPARAM wparam = (WPARAM)((IRSDK_BROADCAST_RELOAD_TEXTURES & 0xFFFFU) | ((mode & 0xFFFFU) << 16));
    LPARAM lparam = (LPARAM)car_idx;
    if (!SendNotifyMessageA(HWND_BROADCAST, msg, wparam, lparam)) {
        ExitProcess(3);
    }

    ExitProcess(0);
}
