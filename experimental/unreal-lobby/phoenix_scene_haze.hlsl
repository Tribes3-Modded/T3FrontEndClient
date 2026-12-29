// Viewport coordinates keep the heat shimmer stable when the window is resized.
float2 uv = GetViewportUV(Parameters);
float edge = smoothstep(0.25, 0.53, abs(uv.x - 0.48));
float foreground = smoothstep(0.64, 1.02, uv.y);
float haze = saturate(edge * .43 + foreground * .78);
float ripples = sin(uv.y * 172.0 + uv.x * 15.0 - Clock * 2.1);
float turbulence = sin(uv.y * 83.0 - uv.x * 31.0 + Clock * 1.6);
float2 offset = float2((ripples + turbulence * .58) * .0011,
    sin(uv.x * 103.0 + uv.y * 38.0 - Clock * 2.3) * .00038) * haze;
const uint InputScene = 14; // PPI_PostProcessInput0
float2 bufferUV = ClampSceneTextureUV(ViewportUVToSceneTextureUV(saturate(uv + offset), InputScene), InputScene);
float3 color = SceneTextureLookup(bufferUV, InputScene, true).rgb;
float3 warm = color * float3(1.055, .974, .893);
float vignette = smoothstep(.27, .73, length((uv - .5) * float2(1.0, .85)));
return lerp(SceneInput.rgb, warm * (1.0 - .11 * vignette), .91);
