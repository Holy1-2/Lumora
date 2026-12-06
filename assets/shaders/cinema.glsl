//!DESC Lumora · Cinema
//!HOOK MAIN
//!BIND HOOKED

// Gentle S-curve contrast, lifted blacks and a barely-there warm highlight
// roll-off. Designed for a dark room, not a showroom.
vec4 hook() {
    vec4 sampleColor = HOOKED_texOff(0.0);
    vec3 color = sampleColor.rgb;

    color = (color - 0.5) * 1.06 + 0.5;
    color = color + 0.012 * (1.0 - color);          // lift shadows
    color *= vec3(1.018, 1.0, 0.982);               // warm highlights

    float luma = dot(color, vec3(0.2126, 0.7152, 0.0722));
    color = mix(vec3(luma), color, 1.04);           // touch of saturation

    float high = smoothstep(0.72, 1.0, luma);
    color = mix(color, color * vec3(1.0, 0.985, 0.955), high * 0.5);

    return vec4(clamp(color, 0.0, 1.0), sampleColor.a);
}
