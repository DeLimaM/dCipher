#include "gl.h"
#include "log.h"

/* Configs asked from eglChooseConfig, among which the 5-6-5 one is taken. */
#define CONFIGS_WANTED 32

/* lcd_ioctl.h of the BSP: CTL_CODE(FILE_DEVICE_UNKNOWN, 10001 and up, METHOD_BUFFERED, FILE_ANY_ACCESS), and the plane
 * that EGL renders into ("EGL Using Au13XXLCD Overlay #2" in the kernel's debug output). */
#define LCD_OVERLAY_ENABLE 0x229C44
#define LCD_OVERLAY_DISABLE 0x229C48
#define LCD_OVERLAY_CREATE 0x229C4C
#define LCD_OVERLAY_DESTROY 0x229C50
#define LCD_COLORKEY_GET 0x229C5C
#define LCD_OVERLAY_CONFIG 0x229C74
#define OGL_PLANE 2
#define DEFAULT_KEY 0x000008 /* red, green, blue: ColorKey of the display driver's registry key */

#define DEFINE(lib, ret, name, params) ret(*name) params;
ENTRY_POINTS(DEFINE)

#define NAME(lib, ret, name, params) {lib, #name},
static const struct {
    int library;
    const char *name;
} entries[] = {ENTRY_POINTS(NAME)};
#define COUNT(lib, ret, name, params) +1
static FARPROC found[0 ENTRY_POINTS(COUNT)];

/* Gives each entry point its address from `found`, in the order of ENTRY_POINTS. */
static void assign_entry_points(void)
{
    unsigned i = 0;
/* Through void (*)(void), the generic function pointer type that casts to any other without a warning. */
#define ASSIGN(lib, ret, name, params) name = (ret(*) params)(void (*)(void))found[i++];
    ENTRY_POINTS(ASSIGN)
}

static const WCHAR *const library_names[] = {L"libEGL.dll", L"libGLESv2.dll"};
static HMODULE libraries[2];

static EGLDisplay display;
static EGLSurface surface;
static EGLContext context;
int gl_width, gl_height;

/* Copies an ASCII string into a UTF-16 buffer of `size` characters, cut if needed. */
static void widen(const char *text, WCHAR *out, unsigned size)
{
    unsigned i = 0;
    if (text)
        for (; text[i] && i + 1 < size; i++)
            out[i] = (BYTE)text[i];
    out[i] = 0;
}

/* Logs "<label> <text>", with "(null)" for a missing text. */
static void log_text(LPCWSTR label, const char *text)
{
    WCHAR wide[300], line[340];
    widen(text ? text : "(null)", wide, 300);
    wsprintfW(line, L"%s %s", label, wide);
    log_wide(line);
}

/* Logs "<step> failed, egl error 0x...". */
static void egl_failed(LPCWSTR step)
{
    WCHAR line[96];
    wsprintfW(line, L"%s failed, egl error 0x%x", step, (unsigned)eglGetError());
    log_wide(line);
}

BOOL gl_ok(LPCWSTR step)
{
    GLenum error = glGetError();
    if (error == GL_NO_ERROR)
        return TRUE;
    WCHAR line[96];
    wsprintfW(line, L"%s: gl error 0x%x", step, error);
    log_wide(line);
    return FALSE;
}

static BOOL find_entry_points(void)
{
    for (unsigned i = 0; i < 2; i++) {
        libraries[i] = LoadLibraryW(library_names[i]);
        WCHAR line[96];
        if (!libraries[i]) {
            wsprintfW(line, L"LoadLibraryW %s failed, error %u", library_names[i], GetLastError());
            log_wide(line);
            return FALSE;
        }
    }
    for (unsigned i = 0; i < sizeof entries / sizeof entries[0]; i++) {
#ifdef UNDER_CE
        WCHAR name[48];
        widen(entries[i].name, name, 48);
        found[i] = GetProcAddressW(libraries[entries[i].library], name);
#else
        found[i] = GetProcAddress(libraries[entries[i].library], entries[i].name);
#endif
        if (!found[i]) {
            log_text(L"missing export", entries[i].name);
            return FALSE;
        }
    }
    assign_entry_points();
    log_line("entry points found");
    return TRUE;
}

BOOL gl_load(void)
{
    if (find_entry_points())
        return TRUE;
    gl_unload();
    return FALSE;
}

void gl_unload(void)
{
    for (unsigned i = 0; i < 2; i++) {
        if (libraries[i])
            FreeLibrary(libraries[i]);
        libraries[i] = NULL;
    }
}

int gl_overlay(BOOL shown)
{
    DWORD plane = OGL_PLANE;
    HDC screen = GetDC(NULL);
    int done = ExtEscape(screen, shown ? LCD_OVERLAY_ENABLE : LCD_OVERLAY_DISABLE, sizeof plane, (const char *)&plane, 0,
                         NULL);
    ReleaseDC(NULL, screen);
    return done;
}

COLORREF gl_key_colour(void)
{
    DWORD key[2] = {DEFAULT_KEY, 0}; /* the colour, then the bits compared */
    HDC screen = GetDC(NULL);
    ExtEscape(screen, LCD_COLORKEY_GET, 0, NULL, sizeof key, (char *)key);
    ReleaseDC(NULL, screen);
    return RGB(key[0] >> 16, key[0] >> 8, key[0]);
}

/* OVERLAY_IOCTL of lcd_ioctl.h: the registers of a plane. */
typedef struct {
    DWORD plane, place, size, format, buffers, flags, reserved[2];
} Plane;
#define PLANE_READ 1 /* for LCD_OVERLAY_CONFIG: fills the registers in */
#define PLANE_AS_GIVEN 2 /* for LCD_OVERLAY_CREATE: keeps the priority given */

static Plane borrowed;

static void plane_escape(int code, Plane *plane)
{
    HDC screen = GetDC(NULL);
    ExtEscape(screen, code, sizeof *plane, (const char *)plane, 0, NULL);
    ReleaseDC(NULL, screen);
}

static BOOL plane_read(Plane *plane)
{
    *plane = (Plane){.plane = OGL_PLANE, .flags = PLANE_READ};
    plane_escape(LCD_OVERLAY_CONFIG, plane);
    return plane->place || plane->size || plane->format;
}

BOOL gl_plane_taken(void)
{
    Plane now;
    return plane_read(&now);
}

void gl_plane_borrow(void)
{
    if (!plane_read(&borrowed))
        return;
    Plane plane = borrowed;
    plane_escape(LCD_OVERLAY_DESTROY, &plane);
}

void gl_plane_return(void)
{
    Plane now;
    if ((!borrowed.place && !borrowed.size && !borrowed.format) || plane_read(&now))
        return;
    now = borrowed;
    now.flags = PLANE_AS_GIVEN;
    plane_escape(LCD_OVERLAY_CREATE, &now);
}

BOOL gl_start(HWND window)
{
    static const EGLint config_wanted[] = {
        EGL_RED_SIZE,       5, EGL_GREEN_SIZE, 6, EGL_BLUE_SIZE, 5, EGL_ALPHA_SIZE, 0, EGL_DEPTH_SIZE, 16,
        EGL_SURFACE_TYPE,   EGL_WINDOW_BIT,     EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_NONE,
    };
    static const EGLint context_wanted[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    EGLint major = 0, minor = 0, count = 0;
    EGLConfig configs[CONFIGS_WANTED];
    EGLConfig config = NULL;
    WCHAR line[96];

    display = eglGetDisplay(NULL);
    if (!display) {
        egl_failed(L"eglGetDisplay");
        return FALSE;
    }
    if (!eglInitialize(display, &major, &minor)) {
        egl_failed(L"eglInitialize");
        return FALSE;
    }
    wsprintfW(line, L"egl %d.%d", major, minor);
    log_wide(line);
    log_text(L"egl vendor", eglQueryString(display, EGL_VENDOR));
    log_text(L"egl version", eglQueryString(display, EGL_VERSION));
    if (!eglBindAPI(EGL_OPENGL_ES_API)) {
        egl_failed(L"eglBindAPI");
        return FALSE;
    }
    if (!eglChooseConfig(display, config_wanted, configs, CONFIGS_WANTED, &count) || count < 1) {
        egl_failed(L"eglChooseConfig");
        return FALSE;
    }
    for (EGLint i = 0; i < count && i < CONFIGS_WANTED && !config; i++) {
        EGLint r = 0, g = 0, b = 0, a = 0, depth = 0;
        eglGetConfigAttrib(display, configs[i], EGL_RED_SIZE, &r);
        eglGetConfigAttrib(display, configs[i], EGL_GREEN_SIZE, &g);
        eglGetConfigAttrib(display, configs[i], EGL_BLUE_SIZE, &b);
        eglGetConfigAttrib(display, configs[i], EGL_ALPHA_SIZE, &a);
        eglGetConfigAttrib(display, configs[i], EGL_DEPTH_SIZE, &depth);
        if (r == 5 && g == 6 && b == 5 && a == 0 && depth > 0) {
            config = configs[i];
            wsprintfW(line, L"depth bits %d", depth);
            log_wide(line);
        }
    }
    wsprintfW(line, L"configs %d", count);
    log_wide(line);
    if (!config) {
        log_line("no 5-6-5 config with depth");
        return FALSE;
    }
    surface = eglCreateWindowSurface(display, config, window, NULL);
    if (!surface) {
        egl_failed(L"eglCreateWindowSurface");
        return FALSE;
    }
    context = eglCreateContext(display, config, NULL, context_wanted);
    if (!context) {
        egl_failed(L"eglCreateContext");
        return FALSE;
    }
    if (!eglMakeCurrent(display, surface, surface, context)) {
        egl_failed(L"eglMakeCurrent");
        return FALSE;
    }
    wsprintfW(line, L"overlay %d enable %d", OGL_PLANE, gl_overlay(TRUE));
    log_wide(line);
    EGLint w = 0, h = 0;
    eglQuerySurface(display, surface, EGL_WIDTH, &w);
    eglQuerySurface(display, surface, EGL_HEIGHT, &h);
    wsprintfW(line, L"surface %dx%d", w, h);
    log_wide(line);
    if (w > 0 && h > 0) {
        gl_width = w;
        gl_height = h;
    }
    log_text(L"gl vendor", glGetString(GL_VENDOR));
    log_text(L"gl renderer", glGetString(GL_RENDERER));
    log_text(L"gl version", glGetString(GL_VERSION));
    log_text(L"glsl version", glGetString(GL_SHADING_LANGUAGE_VERSION));
    return TRUE;
}

static GLuint compile(GLenum kind, const char *source, LPCWSTR label)
{
    GLuint shader = glCreateShader(kind);
    glShaderSource(shader, 1, &source, NULL);
    glCompileShader(shader);
    GLint status = 0;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &status);
    char info[256];
    GLsizei length = 0;
    glGetShaderInfoLog(shader, sizeof info, &length, info);
    info[length > 0 && length < (GLsizei)sizeof info ? length : 0] = 0;
    WCHAR line[64];
    wsprintfW(line, L"%s compiled %d:", label, status);
    log_text(line, info);
    return status ? shader : 0;
}

GLuint gl_program(const char *vertex, const char *fragment, const char *first, const char *second, LPCWSTR label)
{
    GLuint vs = compile(GL_VERTEX_SHADER, vertex, L"vertex shader");
    GLuint fs = compile(GL_FRAGMENT_SHADER, fragment, L"fragment shader");
    if (!vs || !fs)
        return 0;
    GLuint program = glCreateProgram();
    glAttachShader(program, vs);
    glAttachShader(program, fs);
    glBindAttribLocation(program, 0, first);
    glBindAttribLocation(program, 1, second);
    glLinkProgram(program);
    GLint status = 0;
    glGetProgramiv(program, GL_LINK_STATUS, &status);
    char info[256];
    GLsizei length = 0;
    glGetProgramInfoLog(program, sizeof info, &length, info);
    info[length > 0 && length < (GLsizei)sizeof info ? length : 0] = 0;
    WCHAR line[64];
    wsprintfW(line, L"%s linked %d:", label, status);
    log_text(line, info);
    return status ? program : 0;
}

BOOL gl_swap(void)
{
    if (eglSwapBuffers(display, surface))
        return TRUE;
    egl_failed(L"eglSwapBuffers");
    return FALSE;
}

void gl_stop(void)
{
    if (!display)
        return;
    eglMakeCurrent(display, NULL, NULL, NULL);
    if (context)
        eglDestroyContext(display, context);
    if (surface)
        eglDestroySurface(display, surface);
    eglTerminate(display);
    display = surface = context = NULL;
}
