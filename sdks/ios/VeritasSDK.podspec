Pod::Spec.new do |s|
  s.name             = 'VeritasSDK'
  s.version          = '0.2.0'
  s.summary          = 'Native iOS capture SDK for Veritas identity verification'
  s.description      = 'AVFoundation document and selfie capture with the Veritas /j journey contract.'
  s.homepage         = 'https://github.com/ledgercross-team/veritas-serverless'
  s.license          = { :type => 'MIT' }
  s.author           = { 'Veritas' => 'support@veritas.example' }
  s.source           = {
    :git => 'https://github.com/ledgercross-team/veritas-serverless.git',
    :tag => 'ios/v0.2.0',
  }
  s.platform         = :ios, '14.0'
  s.swift_version    = '5.9'
  s.source_files     = 'Sources/VeritasSDK/**/*.swift'
  s.frameworks       = 'AVFoundation', 'UIKit'
  s.static_framework = true
end
