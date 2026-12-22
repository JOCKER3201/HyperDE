.pragma library

// What a swipe from the bottom edge means. The finger is followed the way Android's gesture navigation follows it: its
// velocity, whether it runs along the edge, whether it has paused. The thresholds and the pause detection (isPaused)
// are AOSP Launcher3's (OtherActivityInputConsumer, MotionPauseDetector; copyright The Android Open Source Project,
// Apache License 2.0, see LICENSE-APACHE), rewritten in JavaScript and changed to fit. The compositor reports the
// finger's offset from where it went down (patches/hyprland/0004 in HyperDE). Offsets are logical pixels, times
// milliseconds; Android's dp count as logical pixels.
//
// Outcomes: "previous" and "next" (along the edge, to the right and to the left, as on Android); otherwise by where the
// finger is: "recents" (the overview) from RELEASE_MIN_HEIGHT above the bottom edge up to the launcher distance of
// travel, "home" (the app launcher) beyond it, "none" closer to the edge.

// quickstep_fling_threshold_speed: a release faster than this, in px/ms, is a fling.
var FLING_SPEED = 0.5;
// motion_pause_detector_speed_*: how slow a pausing finger is, and how fast it moves again once it has paused.
var PAUSE_SPEED_VERY_SLOW = 0.0285;
var PAUSE_SPEED_SOMEWHAT_FAST = 0.285;
var PAUSE_SPEED_FAST = 1.4;
var PAUSE_RAPID_DECELERATION = 0.6;
// motion_pause_detector_min_displacement_from_app: below this much upward travel neither a pause nor a slow swipe
// counts.
var MIN_UP_DISTANCE = 36;
// MotionPauseDetector.FORCE_PAUSE_TIMEOUT: a finger that sends no motion for this long has paused.
var PAUSE_TIMEOUT = 300;
// OtherActivityInputConsumer.OVERVIEW_MIN_DEGREES: flatter than this, the swipe runs along the edge.
var ALONG_EDGE_DEGREES = 15;
// Travel along the edge that switches windows. Android switches once its recent apps have scrolled to the next task;
// here a distance stands in for that.
var SWITCH_DISTANCE = 48;
// The samples a velocity is measured over.
var VELOCITY_WINDOW = 80;
// Released closer to the bottom edge than this, in px, a swipe comes to nothing.
var RELEASE_MIN_HEIGHT = 10;

function create() {
    return {
        "samples": [],
        "dx": 0,
        "dy": 0,
        "paused": false,
        "everPaused": false,
        "previousVelocity": null,
        "alongEdge": true
    };
}

function velocity(state) {
    const samples = state.samples;
    if (samples.length < 2)
        return { "x": 0, "y": 0 };
    const last = samples[samples.length - 1];
    let first = samples[samples.length - 2];
    for (let i = samples.length - 3; i >= 0 && last.t - samples[i].t <= VELOCITY_WINDOW; i--)
        first = samples[i];
    const dt = last.t - first.t;
    if (dt <= 0)
        return { "x": 0, "y": 0 };
    return { "x": (last.x - first.x) / dt, "y": (last.y - first.y) / dt };
}

function pauseAllowed(state) {
    return -state.dy >= MIN_UP_DISTANCE && !state.alongEdge;
}

function switching(state) {
    return state.alongEdge && Math.abs(state.dx) >= SWITCH_DISTANCE;
}

function side(dx) {
    return dx > 0 ? "previous" : "next";
}

function isPaused(state, velocity, previousVelocity) {
    const speed = Math.abs(velocity);
    const previousSpeed = Math.abs(previousVelocity);
    if (state.paused)
        return speed < PAUSE_SPEED_FAST || previousSpeed < PAUSE_SPEED_FAST;
    if ((velocity < 0) !== (previousVelocity < 0))
        return false;
    if (speed < PAUSE_SPEED_VERY_SLOW && previousSpeed < PAUSE_SPEED_VERY_SLOW)
        return true;
    // The first pause comes sooner: a sharp slowdown short of a fast swipe counts as well.
    return !state.everPaused && speed < previousSpeed * PAUSE_RAPID_DECELERATION && speed < PAUSE_SPEED_SOMEWHAT_FAST;
}

function move(state, time, dx, dy) {
    state.samples.push({ "t": time, "x": dx, "y": dy });
    while (state.samples.length > 2 && time - state.samples[0].t > VELOCITY_WINDOW * 2)
        state.samples.shift();
    state.dx = dx;
    state.dy = dy;
    // Flat either way: what decides a release is where the finger is, so a finger back below where it went down is
    // no swipe along the edge (Android counts any way down as one).
    state.alongEdge = Math.atan2(Math.abs(dy), Math.abs(dx)) * 180 / Math.PI <= ALONG_EDGE_DEGREES;

    const vy = velocity(state).y;
    if (!pauseAllowed(state)) {
        state.paused = false;
    } else if (state.previousVelocity !== null) {
        state.paused = isPaused(state, vy, state.previousVelocity);
        if (state.paused)
            state.everPaused = true;
    }
    state.previousVelocity = vy;
}

// The finger sent no motion for PAUSE_TIMEOUT.
function stalled(state) {
    if (!pauseAllowed(state))
        return;
    state.paused = true;
    state.everPaused = true;
}

// What lifting the finger now would do, heightAboveEdge above the bottom edge.
function predicted(state, heightAboveEdge, launcherDistance) {
    if (state.alongEdge)
        return switching(state) ? side(state.dx) : "none";
    if (heightAboveEdge < RELEASE_MIN_HEIGHT)
        return "none";
    return -state.dy >= launcherDistance ? "home" : "recents";
}

// The finger lifted at (dx, dy), heightAboveEdge above the bottom edge.
function release(state, time, dx, dy, heightAboveEdge, launcherDistance) {
    move(state, time, dx, dy);
    // A quick flick along the edge switches windows short of the full distance, as on Android.
    const v = velocity(state);
    if (state.alongEdge && Math.abs(v.x) > FLING_SPEED && Math.abs(dx) >= SWITCH_DISTANCE / 2)
        return side(dx);
    return predicted(state, heightAboveEdge, launcherDistance);
}
