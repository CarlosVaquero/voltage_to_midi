// Pedal -> SuperCollider. Evaluate the whole block.
(
s.waitForBoot {
    ~pedal = Bus.control(s, 1);

    // 1) MIDI: pedal2midi shows up as a MIDI source
    MIDIClient.init;
    MIDIIn.connectAll;
    MIDIdef.cc(\pedal, { |val| ~pedal.set(val / 127) }, ccNum: 11, chan: 0);

    // 2) OSC (finer resolution): run pedal2midi with --osc 127.0.0.1:57120
    OSCdef(\pedalOSC, { |msg| ~pedal.set(msg[1]) }, '/pedal');

    // demo: pedal sweeps a filter
    ~demo = {
        var p = In.kr(~pedal).lag(0.02);
        RLPF.ar(Saw.ar([110, 110.5]), p.linexp(0, 1, 200, 8000), 0.2) * 0.1
    }.play;
};
)
