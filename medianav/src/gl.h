/*
 * OpenGL ES 2.0 on a full-screen window of the unit: the ROM's libEGL.dll and libGLESv2.dll, loaded at run time (the
 * linker only imports from COREDLL.dll), a context, and the plane of the screen it draws on. Shared by gpu.c and
 * gltest.c. Each step and each failure is a line of the log.
 *
 * EGL draws on overlay plane 2 of the LCD controller, over the plane of the windows. The display driver shows the
 * overlay only where the windows have the key colour: a window that draws with the GPU is painted in that colour, and
 * the windows above it stay visible.
 */
#ifndef GL_H
#define GL_H

#include "wince.h"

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
#define GL_SRC_ALPHA 0x0302
#define GL_ONE_MINUS_SRC_ALPHA 0x0303
#define GL_BLEND 0x0BE2
#define GL_SHORT 0x1402
#define GL_UNSIGNED_SHORT 0x1403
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
    X(1, void, glBlendFunc, (GLenum, GLenum))                                                                      \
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
    X(1, void, glDrawElements, (GLenum, GLsizei, GLenum, const void *))                                            \
    X(1, void, glGenTextures, (GLsizei, GLuint *))                                                                 \
    X(1, void, glBindTexture, (GLenum, GLuint))                                                                    \
    X(1, void, glActiveTexture, (GLenum))                                                                          \
    X(1, void, glPixelStorei, (GLenum, GLint))                                                                     \
    X(1, void, glTexImage2D, (GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, const void *))        \
    X(1, void, glTexSubImage2D, (GLenum, GLint, GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, const void *))     \
    X(1, void, glTexParameteri, (GLenum, GLenum, GLint))                                                           \
    X(1, void, glReadPixels, (GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, void *))

#define DECLARE(lib, ret, name, params) extern ret(*name) params;
ENTRY_POINTS(DECLARE)
#undef DECLARE

extern int gl_width, gl_height; /* size of the surface */

/* Loads the two libraries and finds every entry point; FALSE when one is missing, the libraries then released. */
BOOL gl_load(void);
void gl_unload(void);
/* Context and surface of a window, made current, and the overlay shown. */
BOOL gl_start(HWND window);
void gl_stop(void);
/* Puts the drawn frame on the screen. */
BOOL gl_swap(void);

/* Shows or hides the overlay plane; the display driver's answer. */
int gl_overlay(BOOL shown);
/* EGL gives a surface the overlay plane when the plane's registers are clear, and otherwise has it copied to the window
 * by the processor. The unit's navigation sets the plane up when it starts and only changes its address afterwards, so
 * that a second program can use it too: gl_plane_borrow clears the registers before gl_start, which sets the same ones
 * again, and gl_plane_return puts them back when they are clear, as gl_stop and the end of the navigation leave them.
 * gl_plane_taken tells whether they are set. */
BOOL gl_plane_taken(void);
void gl_plane_borrow(void);
void gl_plane_return(void);
/* The colour a window takes for the overlay to show over it. */
COLORREF gl_key_colour(void);

/* Logs the GL error after a step when there is one; returns TRUE when there was none. */
BOOL gl_ok(LPCWSTR step);
/* Program from two shaders, with the names of attributes 0 and 1; 0 on failure. */
GLuint gl_program(const char *vertex, const char *fragment, const char *first, const char *second, LPCWSTR label);

#endif
