/*
 * Virtual unit only: OpenGL ES 2.0 test scenes through the unit's own libEGL.dll and libGLESv2.dll.
 *
 * The libraries are ROM modules, loaded at run time (the linker only imports from COREDLL.dll). On a full-screen
 * window surface it renders seven scenes, one eglSwapBuffers each, so that every scene maps to its own GPU jobs:
 *   1. clear only, to an unsaturated colour whose channels all differ (shows channel order and 5-6-5 rounding);
 *   2. clear, then a triangle of one colour (uniform) with corners given in clip space;
 *   3. clear, then a full-screen quad textured with a 2 x 2 texture of four different texels, nearest filtering;
 *   4. depth test LEQUAL, colour and depth cleared: the left half near (z -0.5), then the full screen far (0.5),
 *      both writing their depth; then, without depth writes, the full screen at 0 and at 0.2, both passing on the
 *      right only (the second passes because the first did not write): left half the first colour, right half the
 *      last;
 *   5. colour and depth cleared, then scene 3's quad with linear filtering (scene 4 wrote the depth buffer);
 *   6. clear, then one triangle strip of 200 slices 4 pixels wide over the lower three quarters of the screen, in one
 *      colour: some 34 triangles reach each block of tiles, more than a block's polygon list holds, so that the
 *      GPU continues the lists in its heap;
 *   7. face culling, with a 2 x 2 texture in 5-6-5 and a fragment shader that keeps the texture's colour and sets
 *      alpha to 1: in the top half, culling the back faces, a quad of counter-clockwise triangles on the left and
 *      one of clockwise triangles on the right; in the bottom half, culling the front faces, the same two quads;
 *      then, culling both, two full-screen quads, one of each kind. With the default front face (counter-clockwise)
 *      the top left and bottom right quadrants show the texture, the two others and the full-screen quads nothing.
 * Clear colours differ per scene and none is black, so the PP job's clear colour tells which scene a job belongs to
 * and a cleared frame is told from an empty buffer. Positions are in clip space with no matrix, so the vertex shader
 * outputs can be computed by hand.
 *
 * The surface takes the first config with exactly 5-6-5 bits, no alpha and a depth buffer, the format of the panel and
 * of nngnavi's surface: eglChooseConfig sorts configs with more colour bits first. EGL renders into overlay plane 2 of the LCD
 * and leaves it disabled (on the unit, AppMain enables it for nngnavi), so the program enables it itself with the
 * display driver's LCD_OVERLAY_ENABLE escape (lcd_ioctl.h of the BSP).
 *
 * With a file named gltest.hold next to the executable, the program waits for a tap after each swap, so that the
 * frame can be looked at on the screen; the log says when (scene N held).
 *
 * With a file named gltest.readback next to the executable, each scene is also read back with glReadPixels
 * before its swap and written next to it as scene-N.rgba (RGBA, 8 bits per channel, bottom line first). Reading back
 * makes the driver flush the frame early, which can add GPU jobs, so it is off by default.
 *
 * Every step, EGL and GL error and shader log goes to the log next to the executable. No float arithmetic is done
 * at run time: the build is soft-float without a runtime library, so floats only appear as constants.
 */
#include "app.h"
#include "log.h"

#define PM_REMOVE 1
/* lcd_ioctl.h of the BSP: CTL_CODE(FILE_DEVICE_UNKNOWN, 10001, METHOD_BUFFERED, FILE_ANY_ACCESS), and the plane
 * that EGL renders into ("EGL Using Au13XXLCD Overlay #2" in the kernel's debug output). */
#define LCD_OVERLAY_ENABLE 0x229C44
#define OGL_PLANE 2
/* Configs asked from eglChooseConfig, among which the 5-6-5 one is taken. */
#define CONFIGS_WANTED 32

typedef void *EGLDisplay;
typedef void *EGLConfig;
typedef void *EGLSurface;
typedef void *EGLContext;
typedef int EGLint;
typedef unsigned EGLBoolean;
typedef unsigned EGLenum;
typedef unsigned GLenum;
typedef unsigned GLuint;
typedef int GLint;
typedef int GLsizei;
typedef unsigned GLbitfield;
typedef float GLfloat;
typedef char GLchar;
typedef unsigned char GLboolean;

#define EGL_SUCCESS 0x3000
#define EGL_ALPHA_SIZE 0x3021
#define EGL_BLUE_SIZE 0x3022
#define EGL_GREEN_SIZE 0x3023
#define EGL_RED_SIZE 0x3024
#define EGL_DEPTH_SIZE 0x3025
#define EGL_SURFACE_TYPE 0x3033
#define EGL_NONE 0x3038
#define EGL_RENDERABLE_TYPE 0x3040
#define EGL_VENDOR 0x3053
#define EGL_VERSION 0x3054
#define EGL_WIDTH 0x3057
#define EGL_HEIGHT 0x3056
#define EGL_CONTEXT_CLIENT_VERSION 0x3098
#define EGL_OPENGL_ES_API 0x30A0
#define EGL_WINDOW_BIT 0x0004
#define EGL_OPENGL_ES2_BIT 0x0004

#define GL_NO_ERROR 0
#define GL_TRIANGLES 0x0004
#define GL_TRIANGLE_STRIP 0x0005
#define GL_FRONT 0x0404
#define GL_BACK 0x0405
#define GL_FRONT_AND_BACK 0x0408
#define GL_CULL_FACE 0x0B44
#define GL_UNPACK_ALIGNMENT 0x0CF5
#define GL_PACK_ALIGNMENT 0x0D05
#define GL_TEXTURE_2D 0x0DE1
#define GL_UNSIGNED_BYTE 0x1401
#define GL_FLOAT 0x1406
#define GL_RGB 0x1907
#define GL_RGBA 0x1908
#define GL_UNSIGNED_SHORT_5_6_5 0x8363
#define GL_VENDOR 0x1F00
#define GL_RENDERER 0x1F01
#define GL_VERSION 0x1F02
#define GL_LEQUAL 0x0203
#define GL_DEPTH_TEST 0x0B71
#define GL_NEAREST 0x2600
#define GL_LINEAR 0x2601
#define GL_TEXTURE_MAG_FILTER 0x2800
#define GL_TEXTURE_MIN_FILTER 0x2801
#define GL_TEXTURE_WRAP_S 0x2802
#define GL_TEXTURE_WRAP_T 0x2803
#define GL_DEPTH_BUFFER_BIT 0x0100
#define GL_COLOR_BUFFER_BIT 0x4000
#define GL_CLAMP_TO_EDGE 0x812F
#define GL_TEXTURE0 0x84C0
#define GL_FRAGMENT_SHADER 0x8B30
#define GL_VERTEX_SHADER 0x8B31
#define GL_COMPILE_STATUS 0x8B81
#define GL_LINK_STATUS 0x8B82
#define GL_SHADING_LANGUAGE_VERSION 0x8B8C

/* Entry points looked up by name: library index (0 libEGL, 1 libGLESv2), return type, name, parameters. */
#define ENTRY_POINTS(X)                                                                                            \
    X(0, EGLint, eglGetError, (void))                                                                              \
    X(0, EGLDisplay, eglGetDisplay, (void *))                                                                      \
    X(0, EGLBoolean, eglInitialize, (EGLDisplay, EGLint *, EGLint *))                                              \
    X(0, const char *, eglQueryString, (EGLDisplay, EGLint))                                                       \
    X(0, EGLBoolean, eglBindAPI, (EGLenum))                                                                        \
    X(0, EGLBoolean, eglChooseConfig, (EGLDisplay, const EGLint *, EGLConfig *, EGLint, EGLint *))                 \
    X(0, EGLBoolean, eglGetConfigAttrib, (EGLDisplay, EGLConfig, EGLint, EGLint *))                                \
    X(0, EGLSurface, eglCreateWindowSurface, (EGLDisplay, EGLConfig, HWND, const EGLint *))                        \
    X(0, EGLContext, eglCreateContext, (EGLDisplay, EGLConfig, EGLContext, const EGLint *))                        \
    X(0, EGLBoolean, eglMakeCurrent, (EGLDisplay, EGLSurface, EGLSurface, EGLContext))                             \
    X(0, EGLBoolean, eglQuerySurface, (EGLDisplay, EGLSurface, EGLint, EGLint *))                                  \
    X(0, EGLBoolean, eglSwapBuffers, (EGLDisplay, EGLSurface))                                                     \
    X(0, EGLBoolean, eglDestroyContext, (EGLDisplay, EGLContext))                                                  \
    X(0, EGLBoolean, eglDestroySurface, (EGLDisplay, EGLSurface))                                                  \
    X(0, EGLBoolean, eglTerminate, (EGLDisplay))                                                                   \
    X(1, GLenum, glGetError, (void))                                                                               \
    X(1, const char *, glGetString, (GLenum))                                                                      \
    X(1, void, glViewport, (GLint, GLint, GLsizei, GLsizei))                                                       \
    X(1, void, glClearColor, (GLfloat, GLfloat, GLfloat, GLfloat))                                                 \
    X(1, void, glClear, (GLbitfield))                                                                              \
    X(1, void, glEnable, (GLenum))                                                                                 \
    X(1, void, glDisable, (GLenum))                                                                                \
    X(1, void, glDepthFunc, (GLenum))                                                                              \
    X(1, void, glDepthMask, (GLboolean))                                                                           \
    X(1, void, glCullFace, (GLenum))                                                                               \
    X(1, GLuint, glCreateShader, (GLenum))                                                                         \
    X(1, void, glShaderSource, (GLuint, GLsizei, const GLchar *const *, const GLint *))                            \
    X(1, void, glCompileShader, (GLuint))                                                                          \
    X(1, void, glGetShaderiv, (GLuint, GLenum, GLint *))                                                           \
    X(1, void, glGetShaderInfoLog, (GLuint, GLsizei, GLsizei *, GLchar *))                                         \
    X(1, GLuint, glCreateProgram, (void))                                                                          \
    X(1, void, glAttachShader, (GLuint, GLuint))                                                                   \
    X(1, void, glBindAttribLocation, (GLuint, GLuint, const GLchar *))                                             \
    X(1, void, glLinkProgram, (GLuint))                                                                            \
    X(1, void, glGetProgramiv, (GLuint, GLenum, GLint *))                                                          \
    X(1, void, glGetProgramInfoLog, (GLuint, GLsizei, GLsizei *, GLchar *))                                        \
    X(1, void, glUseProgram, (GLuint))                                                                             \
    X(1, GLint, glGetUniformLocation, (GLuint, const GLchar *))                                                    \
    X(1, void, glUniform4f, (GLint, GLfloat, GLfloat, GLfloat, GLfloat))                                           \
    X(1, void, glUniform1i, (GLint, GLint))                                                                        \
    X(1, void, glVertexAttribPointer, (GLuint, GLint, GLenum, GLboolean, GLsizei, const void *))                   \
    X(1, void, glEnableVertexAttribArray, (GLuint))                                                                \
    X(1, void, glDisableVertexAttribArray, (GLuint))                                                               \
    X(1, void, glDrawArrays, (GLenum, GLint, GLsizei))                                                             \
    X(1, void, glGenTextures, (GLsizei, GLuint *))                                                                 \
    X(1, void, glBindTexture, (GLenum, GLuint))                                                                    \
    X(1, void, glActiveTexture, (GLenum))                                                                          \
    X(1, void, glPixelStorei, (GLenum, GLint))                                                                     \
    X(1, void, glTexImage2D, (GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, const void *))        \
    X(1, void, glTexParameteri, (GLenum, GLenum, GLint))                                                           \
    X(1, void, glReadPixels, (GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, void *))

#define DECLARE(lib, ret, name, params) static ret(*name) params;
ENTRY_POINTS(DECLARE)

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
static int width, height;
static BOOL readback;
static BOOL hold;

/* Clip-space corners of the triangle of scene 2, (x, y) per vertex. */
static const GLfloat triangle[] = {-0.5f, -0.5f, 0.5f, -0.5f, 0.0f, 0.5f};
/* Full-screen quad of scene 3 as a strip: x, y, u, v per vertex. */
static const GLfloat quad[] = {
    -1.0f, -1.0f, 0.0f, 0.0f, 1.0f, -1.0f, 1.0f, 0.0f, -1.0f, 1.0f, 0.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f,
};
/* Full-screen quads of scene 4 as strips, x, y, z per vertex: the left half near, then the full screen at 0.5, 0 and
 * 0.2. */
static const GLfloat depth_left[] = {-1.0f, -1.0f, -0.5f, 0.0f, -1.0f, -0.5f, -1.0f, 1.0f, -0.5f, 0.0f, 1.0f, -0.5f};
static const GLfloat depth_far[] = {-1.0f, -1.0f, 0.5f, 1.0f, -1.0f, 0.5f, -1.0f, 1.0f, 0.5f, 1.0f, 1.0f, 0.5f};
static const GLfloat depth_middle[] = {-1.0f, -1.0f, 0.0f, 1.0f, -1.0f, 0.0f, -1.0f, 1.0f, 0.0f, 1.0f, 1.0f, 0.0f};
static const GLfloat depth_near[] = {-1.0f, -1.0f, 0.2f, 1.0f, -1.0f, 0.2f, -1.0f, 1.0f, 0.2f, 1.0f, 1.0f, 0.2f};
/* Scene 6's strip, x, y per vertex: the bottom then the top of slice edge i, at x = -1 + i / 100, from y = -1 to 0.5.
 * The compiler computes the constants. */
#define STRIP_SLICES 200
#define STRIP_EDGE(i) -1.0f + (i) / 100.0f, -1.0f, -1.0f + (i) / 100.0f, 0.5f
#define STRIP_EDGES4(i) STRIP_EDGE(i), STRIP_EDGE((i) + 1), STRIP_EDGE((i) + 2), STRIP_EDGE((i) + 3)
#define STRIP_EDGES16(i) STRIP_EDGES4(i), STRIP_EDGES4((i) + 4), STRIP_EDGES4((i) + 8), STRIP_EDGES4((i) + 12)
#define STRIP_EDGES64(i) STRIP_EDGES16(i), STRIP_EDGES16((i) + 16), STRIP_EDGES16((i) + 32), STRIP_EDGES16((i) + 48)
static const GLfloat strip[] = {
    STRIP_EDGES64(0), STRIP_EDGES64(64), STRIP_EDGES64(128), STRIP_EDGES4(192), STRIP_EDGES4(196), STRIP_EDGE(200),
};
/* 2 x 2 RGBA texture, bottom line first: red, green, then blue, white. */
static const BYTE texels[] = {255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255};
/* Scene 7's quads as two triangles each, x, y, u, v per vertex, the texture over the whole quad. Counter-clockwise:
 * (x0, y0) (x1, y0) (x0, y1), then (x0, y1) (x1, y0) (x1, y1); clockwise: the last two corners of each swapped. */
#define CORNER(x, y, u, v) x, y, u, v
#define QUAD_CCW(x0, y0, x1, y1)                                                                                   \
    CORNER(x0, y0, 0.0f, 0.0f), CORNER(x1, y0, 1.0f, 0.0f), CORNER(x0, y1, 0.0f, 1.0f), CORNER(x0, y1, 0.0f, 1.0f), \
        CORNER(x1, y0, 1.0f, 0.0f), CORNER(x1, y1, 1.0f, 1.0f)
#define QUAD_CW(x0, y0, x1, y1)                                                                                    \
    CORNER(x0, y0, 0.0f, 0.0f), CORNER(x0, y1, 0.0f, 1.0f), CORNER(x1, y0, 1.0f, 0.0f), CORNER(x0, y1, 0.0f, 1.0f), \
        CORNER(x1, y1, 1.0f, 1.0f), CORNER(x1, y0, 1.0f, 0.0f)
#define CULL_QUAD_VERTICES 6
static const GLfloat cull_top[] = {QUAD_CCW(-1.0f, 0.0f, 0.0f, 1.0f), QUAD_CW(0.0f, 0.0f, 1.0f, 1.0f)};
static const GLfloat cull_bottom[] = {QUAD_CCW(-1.0f, -1.0f, 0.0f, 0.0f), QUAD_CW(0.0f, -1.0f, 1.0f, 0.0f)};
static const GLfloat cull_full[] = {QUAD_CCW(-1.0f, -1.0f, 1.0f, 1.0f), QUAD_CW(-1.0f, -1.0f, 1.0f, 1.0f)};
/* Scene 7's 2 x 2 texture in 5-6-5, bottom line first: red, green, then blue, magenta. */
static const WORD texels565[] = {0xF800, 0x07E0, 0x001F, 0xF81F};

static const char vertex_flat[] = "attribute vec4 position;\n"
                                  "void main() { gl_Position = position; }\n";
static const char fragment_flat[] = "precision mediump float;\n"
                                    "uniform vec4 colour;\n"
                                    "void main() { gl_FragColor = colour; }\n";
static const char vertex_textured[] = "attribute vec4 position;\n"
                                      "attribute vec2 uv;\n"
                                      "varying vec2 v_uv;\n"
                                      "void main() { v_uv = uv; gl_Position = position; }\n";
static const char fragment_textured[] = "precision mediump float;\n"
                                        "uniform sampler2D picture;\n"
                                        "varying vec2 v_uv;\n"
                                        "void main() { gl_FragColor = texture2D(picture, v_uv); }\n";
static const char fragment_opaque[] = "precision mediump float;\n"
                                      "uniform sampler2D picture;\n"
                                      "varying vec2 v_uv;\n"
                                      "void main() { gl_FragColor = vec4(texture2D(picture, v_uv).rgb, 1.0); }\n";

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

/* Logs the GL error after a step when there is one; returns TRUE when there was none. */
static BOOL gl_ok(LPCWSTR step)
{
    GLenum error = glGetError();
    if (error == GL_NO_ERROR)
        return TRUE;
    WCHAR line[96];
    wsprintfW(line, L"%s: gl error 0x%x", step, error);
    log_wide(line);
    return FALSE;
}

static BOOL load_entry_points(void)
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

static BOOL start_egl(HWND window)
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
    DWORD plane = OGL_PLANE;
    HDC screen = GetDC(NULL);
    int enabled = ExtEscape(screen, LCD_OVERLAY_ENABLE, sizeof plane, (const char *)&plane, 0, NULL);
    ReleaseDC(NULL, screen);
    wsprintfW(line, L"overlay %d enable %d", OGL_PLANE, enabled);
    log_wide(line);
    EGLint w = 0, h = 0;
    eglQuerySurface(display, surface, EGL_WIDTH, &w);
    eglQuerySurface(display, surface, EGL_HEIGHT, &h);
    wsprintfW(line, L"surface %dx%d", w, h);
    log_wide(line);
    if (w > 0 && h > 0) {
        width = w;
        height = h;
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

/* Program from two shaders, attribute 0 bound to "position" and 1 to "uv"; 0 on failure. */
static GLuint build_program(const char *vertex, const char *fragment, LPCWSTR label)
{
    GLuint vs = compile(GL_VERTEX_SHADER, vertex, L"vertex shader");
    GLuint fs = compile(GL_FRAGMENT_SHADER, fragment, L"fragment shader");
    if (!vs || !fs)
        return 0;
    GLuint program = glCreateProgram();
    glAttachShader(program, vs);
    glAttachShader(program, fs);
    glBindAttribLocation(program, 0, "position");
    glBindAttribLocation(program, 1, "uv");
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

/* Reads the frame back and writes it as scene-N.rgba next to the executable; logs the centre pixel. */
static void read_back(int scene)
{
    DWORD size = (DWORD)width * (DWORD)height * 4;
    BYTE *pixels = VirtualAlloc(NULL, size, MEM_COMMIT, PAGE_READWRITE);
    if (!pixels) {
        log_line("readback: no memory");
        return;
    }
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    gl_ok(L"glReadPixels");
    const BYTE *centre = pixels + ((DWORD)(height / 2) * (DWORD)width + (DWORD)(width / 2)) * 4;
    WCHAR name[32], path[260], line[96];
    wsprintfW(line, L"scene %d centre %02x%02x%02x%02x", scene, centre[0], centre[1], centre[2], centre[3]);
    log_wide(line);
    wsprintfW(name, L"scene-%d.rgba", scene);
    log_beside(name, path, 260);
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD written = 0;
    if (file == INVALID_HANDLE_VALUE || !WriteFile(file, pixels, size, &written, NULL) || written != size)
        log_line("readback: write failed");
    if (file != INVALID_HANDLE_VALUE) {
        FlushFileBuffers(file);
        CloseHandle(file);
    }
    VirtualFree(pixels, 0, MEM_RELEASE);
}

/* Hold mode: logs that the scene is on the screen, then dispatches messages until a tap; FALSE if the queue ends. */
static BOOL wait_for_tap(int scene)
{
    WCHAR line[32];
    wsprintfW(line, L"scene %d held", scene);
    log_wide(line);
    MSG msg;
    for (;;) {
        BOOL got = GetMessageW(&msg, NULL, 0, 0);
        if (got == 0 || got == -1) {
            log_line("hold: message queue ended");
            return FALSE;
        }
        if (msg.message == WM_LBUTTONDOWN)
            return TRUE;
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
}

/* Ends a scene: optional readback, then the swap that hands the frame to the GPU, then the optional hold. */
static BOOL finish_scene(int scene)
{
    WCHAR line[48];
    wsprintfW(line, L"scene %d drawn", scene);
    if (!gl_ok(line))
        return FALSE;
    log_wide(line);
    if (readback)
        read_back(scene);
    if (!eglSwapBuffers(display, surface)) {
        egl_failed(L"eglSwapBuffers");
        return FALSE;
    }
    wsprintfW(line, L"scene %d swapped", scene);
    log_wide(line);
    if (hold && !wait_for_tap(scene))
        return FALSE;
    return TRUE;
}

static BOOL scene_clear(void)
{
    glClearColor(0.8f, 0.4f, 0.2f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    return finish_scene(1);
}

/* Programs built once, by the first scene that uses them. */
static GLuint flat_program, textured_program, opaque_program;

static GLuint flat(void)
{
    if (!flat_program)
        flat_program = build_program(vertex_flat, fragment_flat, L"flat program");
    return flat_program;
}

static GLuint textured(void)
{
    if (!textured_program)
        textured_program = build_program(vertex_textured, fragment_textured, L"textured program");
    return textured_program;
}

static GLuint opaque(void)
{
    if (!opaque_program)
        opaque_program = build_program(vertex_textured, fragment_opaque, L"opaque program");
    return opaque_program;
}

static BOOL scene_triangle(void)
{
    GLuint program = flat();
    if (!program)
        return FALSE;
    glUseProgram(program);
    glUniform4f(glGetUniformLocation(program, "colour"), 0.2f, 0.9f, 0.4f, 1.0f);
    glClearColor(0.1f, 0.2f, 0.6f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glVertexAttribPointer(0, 2, GL_FLOAT, 0, 8, triangle);
    glEnableVertexAttribArray(0);
    glDrawArrays(GL_TRIANGLES, 0, 3);
    glDisableVertexAttribArray(0);
    return finish_scene(2);
}

/* Scene 3 (nearest) or 5 (linear): clear (the buffers of `clear`), then the full-screen quad textured with the 2 x 2
 * texture. */
static BOOL scene_textured(int scene, GLint filter, GLbitfield clear, GLfloat red, GLfloat green, GLfloat blue)
{
    GLuint program = textured();
    if (!program)
        return FALSE;
    GLuint texture = 0;
    glGenTextures(1, &texture);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, texture);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 2, 2, 0, GL_RGBA, GL_UNSIGNED_BYTE, texels);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, filter);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, filter);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    if (!gl_ok(L"texture"))
        return FALSE;
    glUseProgram(program);
    glUniform1i(glGetUniformLocation(program, "picture"), 0);
    glClearColor(red, green, blue, 1.0f);
    glClear(clear);
    glVertexAttribPointer(0, 2, GL_FLOAT, 0, 16, quad);
    glVertexAttribPointer(1, 2, GL_FLOAT, 0, 16, quad + 2);
    glEnableVertexAttribArray(0);
    glEnableVertexAttribArray(1);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    glDisableVertexAttribArray(0);
    glDisableVertexAttribArray(1);
    return finish_scene(scene);
}

/* One quad of scene 4 in one colour. */
static void depth_quad(GLuint program, const GLfloat *corners, GLfloat r, GLfloat g, GLfloat b)
{
    glUniform4f(glGetUniformLocation(program, "colour"), r, g, b, 1.0f);
    glVertexAttribPointer(0, 3, GL_FLOAT, 0, 12, corners);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

static BOOL scene_depth(void)
{
    GLuint program = flat();
    if (!program)
        return FALSE;
    glUseProgram(program);
    glEnable(GL_DEPTH_TEST);
    glDepthFunc(GL_LEQUAL);
    glDepthMask(1);
    glClearColor(0.6f, 0.2f, 0.4f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glEnableVertexAttribArray(0);
    depth_quad(program, depth_left, 1.0f, 0.25f, 0.0f);
    depth_quad(program, depth_far, 0.0f, 0.75f, 0.0f);
    glDepthMask(0);
    depth_quad(program, depth_middle, 1.0f, 1.0f, 1.0f);
    depth_quad(program, depth_near, 0.125f, 0.5f, 1.0f);
    glDisableVertexAttribArray(0);
    glDepthMask(1);
    glDisable(GL_DEPTH_TEST);
    return finish_scene(4);
}

static BOOL scene_nearest(void)
{
    return scene_textured(3, GL_NEAREST, GL_COLOR_BUFFER_BIT, 0.4f, 0.6f, 0.8f);
}

static BOOL scene_linear(void)
{
    return scene_textured(5, GL_LINEAR, GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT, 0.2f, 0.8f, 0.6f);
}

static BOOL scene_strip(void)
{
    GLuint program = flat();
    if (!program)
        return FALSE;
    glUseProgram(program);
    glUniform4f(glGetUniformLocation(program, "colour"), 0.375f, 0.625f, 0.875f, 1.0f);
    glClearColor(0.8f, 0.6f, 0.4f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glVertexAttribPointer(0, 2, GL_FLOAT, 0, 8, strip);
    glEnableVertexAttribArray(0);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 2 * (STRIP_SLICES + 1));
    glDisableVertexAttribArray(0);
    return finish_scene(6);
}

/* One draw of scene 7: the vertices of two quads, triangles culled on the side given. */
static void cull_draw(GLenum side, const GLfloat *vertices)
{
    glCullFace(side);
    glVertexAttribPointer(0, 2, GL_FLOAT, 0, 16, vertices);
    glVertexAttribPointer(1, 2, GL_FLOAT, 0, 16, vertices + 2);
    glDrawArrays(GL_TRIANGLES, 0, 2 * CULL_QUAD_VERTICES);
}

static BOOL scene_cull(void)
{
    GLuint program = opaque();
    if (!program)
        return FALSE;
    GLuint texture = 0;
    glGenTextures(1, &texture);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, texture);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 2);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGB, 2, 2, 0, GL_RGB, GL_UNSIGNED_SHORT_5_6_5, texels565);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    if (!gl_ok(L"texture"))
        return FALSE;
    glUseProgram(program);
    glUniform1i(glGetUniformLocation(program, "picture"), 0);
    glClearColor(0.4f, 0.2f, 0.6f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glEnable(GL_CULL_FACE);
    glEnableVertexAttribArray(0);
    glEnableVertexAttribArray(1);
    cull_draw(GL_BACK, cull_top);
    cull_draw(GL_FRONT, cull_bottom);
    cull_draw(GL_FRONT_AND_BACK, cull_full);
    glDisableVertexAttribArray(0);
    glDisableVertexAttribArray(1);
    glCullFace(GL_BACK);
    glDisable(GL_CULL_FACE);
    return finish_scene(7);
}

/* The scenes in order; each one stops the program when it fails. */
static BOOL (*const scenes[])(void) = {
    scene_clear, scene_triangle, scene_nearest, scene_depth, scene_linear, scene_strip, scene_cull,
};

/* Hands pending messages to the window procedure. */
static void pump(void)
{
    MSG msg;
    while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == WM_ERASEBKGND)
        return 1;
    return DefWindowProcW(window, message, wparam, lparam);
}

static void stop_egl(void)
{
    if (!display)
        return;
    eglMakeCurrent(display, NULL, NULL, NULL);
    if (context)
        eglDestroyContext(display, context);
    if (surface)
        eglDestroySurface(display, surface);
    eglTerminate(display);
}

int app_main(HINSTANCE instance)
{
    log_init(L"\\MD\\gltest.log");
    log_line("start");
    WCHAR marker[260];
    log_beside(L"gltest.readback", marker, 260);
    readback = GetFileAttributesW(marker) != INVALID_FILE_ATTRIBUTES;
    log_line(readback ? "readback on" : "readback off");
    log_beside(L"gltest.hold", marker, 260);
    hold = GetFileAttributesW(marker) != INVALID_FILE_ATTRIBUTES;
    log_line(hold ? "hold on" : "hold off");
    if (!load_entry_points()) {
        for (unsigned i = 0; i < 2; i++)
            if (libraries[i])
                FreeLibrary(libraries[i]);
        return 2;
    }
    WNDCLASSW cls = {0};
    cls.lpfnWndProc = window_proc;
    cls.hInstance = instance;
    cls.lpszClassName = L"dCipherGlTest";
    width = GetSystemMetrics(SM_CXSCREEN);
    height = GetSystemMetrics(SM_CYSCREEN);
    HWND window = NULL;
    if (RegisterClassW(&cls))
        window = CreateWindowExW(0, cls.lpszClassName, L"dCipher GL", WS_POPUP | WS_VISIBLE, 0, 0, width, height,
                                 NULL, NULL, instance, NULL);
    int code = 3;
    if (!window) {
        log_line("window failed");
    } else if (start_egl(window)) {
        pump();
        glViewport(0, 0, width, height);
        code = 0;
        for (unsigned i = 0; i < sizeof scenes / sizeof scenes[0] && !code; i++) {
            if (i)
                pump();
            if (!scenes[i]())
                code = 4;
        }
    }
    stop_egl();
    if (window)
        DestroyWindow(window);
    for (unsigned i = 0; i < 2; i++)
        FreeLibrary(libraries[i]);
    log_line(code ? "failed" : "scenes done");
    log_line("exit");
    return code;
}
