param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('recognize', 'speak', 'render')]
    [string]$Action
)

$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

try {
    Add-Type -AssemblyName System.Speech
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json

    if ($Action -eq 'recognize') {
        $language = [System.Globalization.CultureInfo]::GetCultureInfo('en-US')
        $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($language)
        try {
            $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
            $engine.SetInputToWaveFile($request.path)
            $engine.InitialSilenceTimeout = [TimeSpan]::FromSeconds(3)
            $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(1300)
            $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(1300)
            $result = $engine.Recognize()
            if ($null -eq $result) {
                [Console]::WriteLine('null')
            } else {
                @{
                    text = $result.Text
                    confidence = $result.Confidence
                    words = @($result.Words | ForEach-Object {
                        @{ text = $_.Text; confidence = $_.Confidence }
                    })
                } | ConvertTo-Json -Depth 4 -Compress
            }
        } finally {
            $engine.Dispose()
        }
    } else {
        $voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
        try {
            if ($Action -eq 'render') {
                $sampleRate = 16000
                if ($null -ne $request.sample_rate) {
                    $sampleRate = [int]$request.sample_rate
                }
                $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
                    $sampleRate,
                    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
                    [System.Speech.AudioFormat.AudioChannel]::Mono
                )
                $voice.SetOutputToWaveFile($request.path, $format)
            }
            $voice.Speak([string]$request.text)
        } finally {
            $voice.Dispose()
        }
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
