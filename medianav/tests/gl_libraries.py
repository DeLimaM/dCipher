"""libEGL.dll and libGLESv2.dll for tools/cerun.py, answering as the unit's do on success."""

import struct

EGL_WIDTH, EGL_HEIGHT = 0x3057, 0x3056
EGL_ALPHA_SIZE, EGL_BLUE_SIZE, EGL_GREEN_SIZE, EGL_RED_SIZE, EGL_DEPTH_SIZE = 0x3021, 0x3022, 0x3023, 0x3024, 0x3025
GL_UNSIGNED_SHORT_5_6_5 = 0x8363
# Configs that the emulated eglChooseConfig returns, more colour bits first then fewer depth bits first, as EGL sorts
# them.
CONFIGS = {
    0xC1: {EGL_RED_SIZE: 8, EGL_GREEN_SIZE: 8, EGL_BLUE_SIZE: 8, EGL_ALPHA_SIZE: 8, EGL_DEPTH_SIZE: 16},
    0xC2: {EGL_RED_SIZE: 5, EGL_GREEN_SIZE: 6, EGL_BLUE_SIZE: 5, EGL_ALPHA_SIZE: 0, EGL_DEPTH_SIZE: 0},
    0xC0: {EGL_RED_SIZE: 5, EGL_GREEN_SIZE: 6, EGL_BLUE_SIZE: 5, EGL_ALPHA_SIZE: 0, EGL_DEPTH_SIZE: 16},
}


def store(value):
    """An export that writes `value` to the address in argument `index` and returns 1."""

    def answer(index):
        def call(ce, args):
            ce.gdb.write(args[index], struct.pack("<i", value))
            return 1

        return call

    return answer


def text(content):
    """An export that returns the address of a NUL-terminated string."""
    return lambda ce, args: ce.put(content.encode() + b"\0")


def info_log(content):
    """glGetShaderInfoLog / glGetProgramInfoLog: copies `content` and its length."""

    def call(ce, args):
        data = content.encode()[: args[1] - 1]
        ce.gdb.write(args[3], data + b"\0")
        if args[2]:
            ce.gdb.write(args[2], struct.pack("<i", len(data)))
        return 0

    return call


def surface_size(ce, args):
    ce.gdb.write(args[3], struct.pack("<i", {EGL_WIDTH: 800, EGL_HEIGHT: 480}[args[2]]))
    return 1


def libraries(seen):
    """libEGL.dll and libGLESv2.dll answering as on success; `seen` collects the bytes of each texture."""

    def initialize(ce, args):
        ce.gdb.write(args[1], struct.pack("<ii", 1, 4))
        ce.gdb.write(args[2], struct.pack("<i", 4))
        return 1

    def choose(ce, args):
        ce.gdb.write(args[2], struct.pack(f"<{len(CONFIGS)}I", *CONFIGS))
        ce.gdb.write(args[4], struct.pack("<i", len(CONFIGS)))
        return 1

    def config_attrib(ce, args):
        ce.gdb.write(args[3], struct.pack("<i", CONFIGS[args[1]][args[2]]))
        return 1

    def tex_image(ce, args):
        # 2 x 2 texels of the type given.
        size = 4 * (2 if args[7] == GL_UNSIGNED_SHORT_5_6_5 else 4)
        seen.setdefault("texels", []).append(ce.gdb.read(args[8], size))
        return 0

    def gen_textures(ce, args):
        ce.gdb.write(args[1], struct.pack("<I", 7))
        return 0

    egl = {
        "eglGetError": 0x3000,
        "eglGetDisplay": 1,
        "eglInitialize": initialize,
        "eglQueryString": text("ARM"),
        "eglBindAPI": 1,
        "eglChooseConfig": choose,
        "eglGetConfigAttrib": config_attrib,
        "eglCreateWindowSurface": 0x5F,
        "eglCreateContext": 0xC7,
        "eglMakeCurrent": 1,
        "eglQuerySurface": surface_size,
        "eglSwapBuffers": 1,
        "eglDestroyContext": 1,
        "eglDestroySurface": 1,
        "eglTerminate": 1,
    }
    gles = dict.fromkeys(
        [
            "glViewport",
            "glClearColor",
            "glClear",
            "glEnable",
            "glDisable",
            "glDepthFunc",
            "glDepthMask",
            "glCullFace",
            "glShaderSource",
            "glCompileShader",
            "glAttachShader",
            "glBindAttribLocation",
            "glLinkProgram",
            "glUseProgram",
            "glUniform4f",
            "glUniform1i",
            "glVertexAttribPointer",
            "glEnableVertexAttribArray",
            "glDisableVertexAttribArray",
            "glDrawArrays",
            "glDrawElements",
            "glBlendFunc",
            "glTexSubImage2D",
            "glBindTexture",
            "glActiveTexture",
            "glPixelStorei",
            "glTexParameteri",
            "glReadPixels",
            "glGetError",
            "glGetUniformLocation",
        ],
        0,
    )
    gles.update(
        glGetString=text("Mali-200"),
        glCreateShader=0x11,
        glCreateProgram=0x21,
        glGetShaderiv=store(1)(2),
        glGetProgramiv=store(1)(2),
        glGetShaderInfoLog=info_log(""),
        glGetProgramInfoLog=info_log(""),
        glGenTextures=gen_textures,
        glTexImage2D=tex_image,
    )
    return {"libEGL.dll": egl, "libGLESv2.dll": gles}
