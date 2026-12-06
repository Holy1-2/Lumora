//!DESC Lumora · Monochrome
//!HOOK MAIN
//!BIND HOOKED

// Neutral monochrome conversion with a soft filmic highlight roll-off.
vec4 hook() {
    vec4 sampleColor = HOOKED_texOff(0.0);
    float luma = dot(sampleColor.rgb, vec3(0.2126, 0.7152, 0.0722));
    luma = pow(clamp(luma, 0.0, 1.0), 0.96);
    luma = mix(luma, luma * (1.0 - 0.10 * luma), 0.35);
    return vec4(vec3(clamp(luma, 0.0, 1.0)), sampleColor.a);
}
