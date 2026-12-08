CREATE DATABASE IF NOT EXISTS `repoflow_bdd`;
CREATE USER IF NOT EXISTS 'repoflow'@'%' IDENTIFIED BY 'repoflow';
GRANT ALL PRIVILEGES ON `repoflow_bdd`.* TO 'repoflow'@'%';