// Only loaded inside the isolated headless shell of tests/extension/run-headless.sh
export default class TestHelper {
    enable() {
        global.context.unsafe_mode = true;
    }

    disable() {
    }
}
