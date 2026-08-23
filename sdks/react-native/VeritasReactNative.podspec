Pod::Spec.new do |s|
  s.name             = 'VeritasReactNative'
  s.version          = '0.1.0'
  s.summary          = 'React Native bridge for the Veritas native SDKs'
  s.description      = 'Web-SDK-shaped lifecycle events over native iOS and Android capture.'
  s.homepage         = 'https://github.com/ledgercross-team/veritas-serverless'
  s.license          = { :type => 'MIT' }
  s.author           = { 'Veritas' => 'support@veritas.example' }
  s.source           = { :git => 'https://github.com/ledgercross-team/veritas-serverless.git' }
  s.platform         = :ios, '14.0'
  s.source_files     = 'ios/**/*.{h,m,mm,swift}'
  s.dependency 'React-Core'
  s.dependency 'VeritasSDK'
  s.swift_version    = '5.9'
end
