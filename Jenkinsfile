// Pipeline Jenkins CI/CD : Checkout -> Préparation -> Tests -> Analyse qualité -> Build Docker
//                          -> Publication -> Déploiement -> Vérification.
// Chaque étape appelle un script de ci/ : ce qui est lancé à la main est exactement ce que Jenkins exécute.
//
// Credentials Jenkins attendus (créés par jenkins/casc.yaml) :
//   dockerhub             Username/Password : utilisateur Docker Hub + jeton d'accès
//   sonar-token           Secret text       : jeton d'analyse SonarQube
//   k8s-postgres-password Secret text       : mot de passe PostgreSQL (devient un Secret Kubernetes)
//   kubeconfig            Secret file       : accès au cluster Kubernetes distant
pipeline {
  agent any

  options {
    timestamps()
    timeout(time: 60, unit: 'MINUTES')
    disableConcurrentBuilds()
  }

  parameters {
    booleanParam(name: 'DEPLOY', defaultValue: true,
                 description: 'Publier puis déployer (branches main et dev uniquement)')
  }

  environment {
    SONAR_TOKEN = credentials('sonar-token')
    DOCKERHUB   = credentials('dockerhub')          // expose DOCKERHUB_USR et DOCKERHUB_PSW
    IMAGE_PREFIX = "${DOCKERHUB_USR}"
  }

  stages {
    stage('Checkout') {
      steps {
        checkout scm
        script {
          // Étiquette d'image = commit : la version déployée est traçable jusqu'au code.
          env.IMAGE_TAG = sh(script: 'git rev-parse --short HEAD', returnStdout: true).trim()
          env.BRANCH = (env.GIT_BRANCH ?: '').replaceFirst('^origin/', '')
          env.RELEASE_BRANCH = (env.BRANCH in ['main', 'dev']) ? 'true' : 'false'
        }
        echo "Commit ${env.IMAGE_TAG} sur la branche ${env.BRANCH}"
      }
    }

    stage('Préparation') {
      steps { sh 'sh ci/prepare.sh' }
    }

    stage('Tests') {
      steps { sh 'sh ci/run-tests.sh' }
      post {
        always {
          junit allowEmptyResults: true, testResults: 'reports/junit.xml'
          archiveArtifacts artifacts: 'reports/**', allowEmptyArchive: true   // dont reports/htmlcov/index.html
        }
      }
    }

    stage('Analyse qualité') {
      // Le scanner attend le verdict (sonar.qualitygate.wait=true) et échoue si le Quality Gate est rouge :
      // les étapes suivantes (build, publication, déploiement) ne s'exécutent alors pas.
      steps { sh 'sh ci/run-sonar.sh' }
    }

    stage('Build Docker') {
      steps { sh 'sh ci/build-images.sh' }
    }

    stage('Publication') {
      when {
        allOf {
          expression { params.DEPLOY }
          expression { env.RELEASE_BRANCH == 'true' }
          expression { env.DOCKERHUB_PSW?.trim() }      // sans jeton Docker Hub : étape ignorée
        }
      }
      steps {
        sh 'DOCKER_USERNAME="$DOCKERHUB_USR" DOCKER_TOKEN="$DOCKERHUB_PSW" EXTRA_TAG="$BRANCH" sh ci/publish-images.sh'
      }
    }

    stage('Déploiement') {
      when {
        allOf {
          expression { params.DEPLOY }
          expression { env.RELEASE_BRANCH == 'true' }
        }
      }
      steps {
        withCredentials([file(credentialsId: 'kubeconfig', variable: 'KUBECONFIG'),
                         string(credentialsId: 'k8s-postgres-password', variable: 'POSTGRES_PASSWORD')]) {
          sh 'sh ci/deploy.sh'
        }
      }
    }

    stage('Vérification') {
      when {
        allOf {
          expression { params.DEPLOY }
          expression { env.RELEASE_BRANCH == 'true' }
        }
      }
      steps {
        withCredentials([file(credentialsId: 'kubeconfig', variable: 'KUBECONFIG')]) {
          sh 'sh ci/verify-deploy.sh'
        }
      }
    }
  }

  post {
    success { echo "Version ${env.IMAGE_TAG} validée." }
    failure { echo 'Build en échec : voir l\'étape en rouge (tests, couverture < 80 %, Quality Gate, build, déploiement ou vérification).' }
  }
}
