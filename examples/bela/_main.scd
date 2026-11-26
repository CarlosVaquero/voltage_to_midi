// Bela: pedal on analog input 0 controls a filter sweep.
// Analog inputs are only visible to the server (scsynth), not to sclang.
s = Server.default;
s.options.numAnalogInChannels = 8;
s.options.numAnalogOutChannels = 8;
s.options.numDigitalChannels = 16;
s.options.blockSize = 16;
s.options.numInputBusChannels = 2;
s.options.numOutputBusChannels = 2;

s.waitForBoot {
    SynthDef(\pedalFilter, {
        // 3.3 V pedal supply reads ~0.81 at full toe (range 0-4.096 V): rescale to 0-1
        var p = (AnalogIn.ar(0) * 1.241).clip(0, 1).lag(0.01);
        var sig = RLPF.ar(Saw.ar([110, 110.5]), p.linexp(0, 1, 200, 8000), 0.2) * 0.1;
        Out.ar(0, sig);
    }).add;
    s.sync;
    Synth(\pedalFilter);
};

ServerQuit.add({ 0.exit });
