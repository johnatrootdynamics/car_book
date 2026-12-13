Pod::Spec.new do |s|
  s.name = 'TrackOpsPayPal'
  s.version = '1.0.0'
  s.summary = 'Track Ops PayPal Checkout bridge'
  s.description = s.summary
  s.homepage = 'https://www.trackops.tech'
  s.license = { :type => 'Proprietary' }
  s.author = 'Track Ops'
  s.source = { :path => '.' }
  s.platform = :ios, '16.4'
  s.swift_version = '5.9'
  s.source_files = '**/*.swift'
  s.dependency 'ExpoModulesCore'
  s.dependency 'PayPal/PayPalPayments', '3.1.1'
end
