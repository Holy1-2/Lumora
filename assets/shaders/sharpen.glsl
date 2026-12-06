//!DESC Lumora · Sharpen
//!HOOK MAIN
//!BIND HOOKED

// A restrained unsharp mask. Keeps skin and grain intact while recovering
// edge definition on soft encodes.
vec4 hook() {
    vec4 center = HOOKED_texOff(0.0);
    vec4 neighbours =
        HOOKED_texOff(vec2(-1.0,  0.0)) +
        HOOKED_texOff(vec2( 1.0,  0.0)) +
        HOOKED_texOff(vec2( 0.0, -1.0)) +
        HOOKED_texOff(vec2( 0.0,  1.0));
    vec4 blur = neighbours * 0.25;
    vec3 sharp = center.rgb + (center.rgb - blur.rgb) * 1.15;
    float luma = dot(sharp, vec3(0.2126, 0.7152, 0.0722));
    // Protect highlights from ringing.
    float guard = smoothstep(0.80, 1.0, luma);
    sharp = mix(sharp, center.rgb, guard * 0.6);
    return vec4(clamp(sharp, 0.0, 1.0), center.a);
}
