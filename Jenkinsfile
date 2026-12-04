// Pipeline Jenkins : tests + couverture, analyse SonarQube, Quality Gate bloquant.
// Prérequis de l'agent : docker, git. Credential Jenkins "sonar-token" (Secret text) = jeton SonarQube.
// Les étapes appellent les mêmes scripts que ceux utilisés en local (ci/*.sh).
pipeline {
  agent any

  options {
    timestamps()
    timeout(time: 30, unit: 'MINUTES')
    disableConcurrentBuilds()
  }

  environment {
    SONAR_TOKEN = credentials('sonar-token')
    // Si Jenkins est lui-même dans Docker, adapter ces deux valeurs à son réseau :
    // SONAR_NETWORK  = 'urban-mobility-sonar'
    // SONAR_SCAN_URL = 'http://sonarqube:9000'
  }

  stages {
    stage('Checkout') {
      steps { checkout scm }
    }

    stage('Tests et couverture') {
      steps { sh 'sh ci/run-tests.sh' }
      post {
        always {
          junit allowEmptyResults: true, testResults: 'reports/junit.xml'
          archiveArtifacts artifacts: 'reports/**', allowEmptyArchive: true   // dont reports/htmlcov/index.html
        }
      }
    }

    stage('SonarQube et Quality Gate') {
      // Le scanner attend le verdict (sonar.qualitygate.wait=true) et échoue si le gate est rouge.
      steps { sh 'sh ci/run-sonar.sh' }
    }
  }

  post {
    failure { echo 'Build en échec : tests, couverture < 80 % ou Quality Gate non respecté.' }
  }
}
